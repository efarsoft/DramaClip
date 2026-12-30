"""故事理解的判据规则：母题词表、集尾落点六分类、人物功能位候选。

所有规则都是**确定性**的，不调用模型。每条命中都带着命中的关键词与行证据，
没有命中就不产出结论（证据不足只进「候选」）。口径来自 spec 第 3 节判据词表。
"""

from __future__ import annotations

from typing import Any

#: 母题候选词表：(稳定 id, 展示名, 关键词)。关键词一律对原句做子串匹配。
MOTIF_LEXICON: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("revenge", "复仇/血债", ("报仇", "复仇", "血债", "害死", "偿命", "杀了我", "不共戴天")),
    ("hidden_identity", "隐藏身份", ("隐藏身份", "其实是", "真身", "假扮", "扮成", "冒充", "马甲")),
    (
        "identity_reveal",
        "身世/认亲",
        ("亲生", "认祖", "真千金", "真少爷", "身世", "抱错", "滴血认亲", "亲子鉴定"),
    ),
    (
        "face_slap",
        "打脸/逆袭",
        ("废物", "打脸", "有眼无珠", "看不起", "退婚", "休书", "跪着", "逆袭"),
    ),
    ("family_wealth", "家产/继承", ("家产", "继承", "遗嘱", "股权", "豪门", "分家", "争产")),
    (
        "romance_misunderstanding",
        "虐恋/误会",
        ("误会", "悔婚", "和离", "休妻", "悔不当初", "一纸休书"),
    ),
    ("workplace", "职场/商战", ("合同", "公司", "开除", "升职", "项目", "总裁", "解约")),
    ("medicine", "神医/医术", ("神医", "针灸", "药方", "手术", "解毒", "救命")),
    ("rebirth", "重生/穿越", ("重生", "穿越", "上一世", "前世", "回到过去", "重来一次")),
    ("system", "系统/金手指", ("系统", "签到", "任务奖励", "面板", "新手礼包")),
    ("contract", "契约/假结婚", ("契约", "协议结婚", "假结婚", "合约", "协议离婚")),
    ("child", "萌宝/亲子", ("宝宝", "孩子", "儿子", "女儿", "亲子", "DNA")),
)

#: 集尾落点六分类（spec 第 3 节）。
ENDING_KINDS: tuple[str, ...] = (
    "逼问",
    "放狠话",
    "抛真相",
    "半句被打断",
    "日常话藏暗雷",
    "停帧留白",
)

#: 人物功能位候选（按开口时长排序）。只作候选，不做剧情判断。
ROLE_LABELS: tuple[str, ...] = ("主角候选", "主要配角候选", "配角候选")
ROLE_NOTE = "按开口时长排序，仅作候选，非剧情判断"

_QUESTION_WORDS = ("到底", "为什么", "是不是你", "是谁", "凭什么", "你敢不敢", "你想怎样", "你怎么")
_THREAT_WORDS = (
    "等着",
    "走着瞧",
    "不会放过",
    "你死定了",
    "给我滚",
    "后悔",
    "跪下",
    "付出代价",
    "饶不了",
    "受死",
)
_TRUTH_WORDS = ("其实", "真相", "原来", "亲生", "不是你", "已经死了", "早就", "秘密", "当年")
_INTERRUPT_TAILS = ("……", "...", "…", "——", "-")


def match_motifs(lines: list[dict[str, Any]], episode_no: int) -> list[dict[str, Any]]:
    """在台词行里找母题关键词；同一母题每集最多保留一条命中。"""
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for motif_id, label, keywords in MOTIF_LEXICON:
        if motif_id in seen:
            continue
        for line in lines:
            text = str(line.get("text") or "")
            keyword = next((word for word in keywords if word in text), None)
            if keyword is None:
                continue
            seen.add(motif_id)
            hits.append(
                {
                    "id": motif_id,
                    "label": label,
                    "keyword": keyword,
                    "episode": episode_no,
                    "t": line.get("start"),
                    "end": line.get("end"),
                    "text": text,
                    "source": line.get("source"),
                }
            )
            break
    return hits


def classify_ending(text: str) -> tuple[str, float, str]:
    """按台词文本给集尾落点分类，返回 (类别, 置信度, 命中规则)。

    规则是启发式，全部标候选；返回的置信度只表示「规则命中得有多直接」，
    不是统计概率。
    """
    raw = (text or "").strip()
    if not raw:
        return "停帧留白", 0.3, "empty_closing_line"
    if raw.endswith(_INTERRUPT_TAILS):
        return "半句被打断", 0.5, "ellipsis_or_dash_tail"
    if raw.endswith(("？", "?")) or any(word in raw for word in _QUESTION_WORDS):
        return "逼问", 0.55, "question_mark_or_interrogative"
    if any(word in raw for word in _THREAT_WORDS):
        return "放狠话", 0.55, "threat_keyword"
    if any(word in raw for word in _TRUTH_WORDS):
        return "抛真相", 0.45, "reveal_keyword"
    return "日常话藏暗雷", 0.3, "default_closing_line"


def role_for_rank(rank: int) -> str:
    """按开口时长名次给功能位候选：第 1 名主角，2–3 名主要配角，其余配角。"""
    if rank <= 1:
        return ROLE_LABELS[0]
    if rank <= 3:
        return ROLE_LABELS[1]
    return ROLE_LABELS[2]
