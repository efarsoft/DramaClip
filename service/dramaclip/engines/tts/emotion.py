"""语义情绪 → 引擎参数的唯一翻译层。

上层（编排器、文案、槽位）只说「这里要什么情绪」，不说模型参数；这张表把语义
翻成各引擎能吃的东西，不支持的引擎静默丢弃。这样换引擎不用改 prompt 与契约。

为什么不让模型**为情绪写台词**：2026-12-08 业主裁决——把秒数/情绪当硬约束写进契约会给
模型一个心理上限，它就会删事实、拆句、写成电报体。这条裁决现在**收窄**成两句：
情绪仍然不是硬约束（不进评分、不设上限），但模型可以在写稿时**可选**标一句它本来
就带着的语气（`emo`，拿不准就留空）。理由是 2026-12-09 实测：整篇线 12 段旁白里
11 段推不出情绪、全部平读，「不固定」这条诉求只靠 role/brief 的结构档位到不了。
"""

from __future__ import annotations

from typing import Any, Final

# 语义档：短剧解说真正用得上的几种，不追情绪分类学的全集。
# 每档给一句人话，`copywriter` 只认这几档，引擎侧各自翻译。
EMOTION_LABELS: Final[tuple[str, ...]] = (
    "urgent",  # 紧迫：开场钩子、倒计时
    "angry",  # 愤怒：被欺压后的反击
    "sad",  # 悲伤：失去、误会
    "afraid",  # 恐惧：威胁逼近
    "surprised",  # 惊讶：反转揭示
    "calm",  # 平静：交代背景
    "suspense",  # 悬念：收尾留钩
)

# IndexTTS 八维情绪向量的维度顺序（`config.yaml` 的 `emo_num` 八组，语义顺序按
# 官方 README：happy/angry/sad/afraid/disgusted/melancholic/surprised/calm）。
_VECTOR_ORDER: Final[tuple[str, ...]] = (
    "happy",
    "angry",
    "sad",
    "afraid",
    "disgusted",
    "melancholic",
    "surprised",
    "calm",
)

# 语义档 → 向量维度。多档会落到同一维（urgent 与 afraid 都是「绷紧」），
# 差异靠强度而不是维度数量撑——八维本来就不是为「紧迫」单开一维。
# 2026-12-09 实测发现 urgent/afraid/suspense 三档原本全落 afraid 维且强度相同，
# 配音参数逐字一样 = 标了不同档也听不出差别。suspense 改走 melancholic（压低
# 留白比绷紧更贴），urgent 与 afraid 靠 `_LABEL_INTENSITY` 拉开。
_LABEL_TO_DIM: Final[dict[str, str]] = {
    "urgent": "afraid",
    "angry": "angry",
    "sad": "sad",
    "afraid": "afraid",
    "surprised": "surprised",
    "calm": "calm",
    "suspense": "melancholic",
}

#: 各档相对 `_DEFAULT_INTENSITY` 的强度系数：同维的两档靠它区分。
_LABEL_INTENSITY: Final[dict[str, float]] = {
    "afraid": 1.25,  # 真恐惧要压满，urgent 只是绷紧
    "suspense": 0.8,  # 悬念是收着说的，给满了就成了惊恐
}

_DEFAULT_INTENSITY: Final[float] = 0.8  # 宁可偏强一点：平读才是失败态
_MAX_SUM: Final[float] = 1.5  # 官方口径：八维总和不超过 1.5，超了会糊


def normalize_emotion(label: str | None) -> str:
    """把外部传入的情绪词收进语义档；认不出的返回空串（等于不设情绪）。"""
    text = str(label or "").strip().lower()
    if not text:
        return ""
    if text in EMOTION_LABELS:
        return text
    # 常见中文/同义写法：只做少量映射，不建词典（建了就要维护，且会掩盖上游写错）
    aliases = {
        "紧张": "urgent",
        "紧迫": "urgent",
        "愤怒": "angry",
        "生气": "angry",
        "悲伤": "sad",
        "难过": "sad",
        "恐惧": "afraid",
        "害怕": "afraid",
        "惊讶": "surprised",
        "反转": "surprised",
        "平静": "calm",
        "冷静": "calm",
        "悬念": "suspense",
    }
    return aliases.get(text, "")


def to_vector(label: str | None, intensity: float = _DEFAULT_INTENSITY) -> list[float]:
    """语义情绪 → IndexTTS 八维向量。认不出返回全零（等于不干预音色）。"""
    norm = normalize_emotion(label)
    if not norm:
        return [0.0] * len(_VECTOR_ORDER)
    dim = _LABEL_TO_DIM.get(norm)
    if dim is None:
        return [0.0] * len(_VECTOR_ORDER)
    strength = max(0.0, min(1.2, float(intensity) * _LABEL_INTENSITY.get(norm, 1.0)))
    vector = [0.0] * len(_VECTOR_ORDER)
    vector[_VECTOR_ORDER.index(dim)] = strength
    total = sum(vector)
    if total > _MAX_SUM:  # 单维上限 1.2 已卡住，这里防未来多维多档叠加
        scale = _MAX_SUM / total
        vector = [round(value * scale, 4) for value in vector]
    return [round(value, 4) for value in vector]


def to_instruct(label: str | None) -> str:
    """语义情绪 → CosyVoice 指令文本。认不出返回空串（等于不加指令）。"""
    norm = normalize_emotion(label)
    if not norm:
        return ""
    instruct = {
        "urgent": "用紧迫的语气，语速稍快，句尾收紧",
        "angry": "用压抑着怒气的声音，咬字加重",
        "sad": "用低沉克制的悲伤语气，语速放慢",
        "afraid": "用发虚、气息不稳的恐惧语气",
        "surprised": "用突然拔高的惊讶语气，重音落在反转处",
        "calm": "用平静叙述的语气，不带情绪起伏",
        "suspense": "用压低嗓音、留白的悬念语气，句尾拖半拍",
    }
    return instruct.get(norm, "")


#: 角色/职责里的词 → 情绪档。键是**短词**，用子串匹配：角色是编排器写的中文短语
#: （「身份与目标」「交易」「悬念」），不是枚举值，做精确匹配会大面积落空。
_ROLE_HINTS: Final[tuple[tuple[str, str], ...]] = (
    ("钩子", "urgent"),
    ("开场", "urgent"),
    ("预告", "urgent"),
    ("导语", "urgent"),
    ("倒计时", "urgent"),
    # 整篇线（剧情解说）的强拍段：模型标 highlight 的那几段（全篇上限 4 处）。
    # 解说在爆点处收紧加快是通行口播形态；不给它档位时这两三段会和其余正文一起
    # 平读（2026-12-09 实测：12 段里 11 段无情绪）。
    ("强拍", "urgent"),
    ("冲突", "angry"),
    ("反击", "angry"),
    ("对质", "angry"),
    ("羞辱", "angry"),
    ("压迫", "angry"),
    ("失去", "sad"),
    ("牺牲", "sad"),
    ("误会", "sad"),
    ("离别", "sad"),
    ("哭", "sad"),
    ("威胁", "afraid"),
    ("追杀", "afraid"),
    ("危险", "afraid"),
    ("绝境", "afraid"),
    ("反转", "surprised"),
    ("真相", "surprised"),
    ("揭秘", "surprised"),
    ("身份", "surprised"),
    ("交易", "suspense"),
    ("悬念", "suspense"),
    ("收尾", "suspense"),
    ("留下", "suspense"),
)


def from_role(role: str, brief: str = "") -> str:
    """按槽位角色/职责推一个情绪档；推不出返回空串（保持引擎原样）。

    这是**兜底**通道：模型没标 `emo` 的段，按编排器写好的 role/brief 推（确定性、
    零往返）。推不出就是平读，不写死默认档——全片一个腔调比平读更糟。
    """
    haystack = f"{role} {brief}"
    for word, label in _ROLE_HINTS:
        if word in haystack:
            return label
    return ""


def for_item(item: Any) -> str:
    """旁白槽位的最终情绪档：显式 `emo` 优先，否则按 `role`/`brief` 推。

    鸭子类型取字段，避免情绪层反向依赖旁白模型。返回空串是**有效答案**（不干预
    引擎的原样发声）——写死默认档会让全片旁白变成同一种腔调，比平读更糟。
    """
    if item is None:
        return ""
    explicit = normalize_emotion(getattr(item, "emo", ""))
    if explicit:
        return explicit
    return from_role(getattr(item, "role", "") or "", getattr(item, "brief", "") or "")

