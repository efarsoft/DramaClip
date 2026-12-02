"""风格种子：同剧不同人成片的声口差异化（视频号高相似限流的合规对策）。

同一部剧、同一个风格档，不同用户跑出来的解说若声口趋同，平台侧的音频/画帧
相似判定会整批误伤。风格种子是**正交于风格档的声口细节抽样**：每次规划随机
抽一个声口倾向（或钉死指定值），让两次生成的解说天然不同。

边界（与母题配方/基本功卡不冲突的前提）：
- 只说「倾向」，不说硬规则；文本自带「与既有约束冲突时以既有约束为准」；
- 不碰节拍/节奏（那是母题配方与风格档的领地——两套节拍永不同场的既有裁决
  不因此破坏，种子可以在配方场合存活）；
- 不碰人称（基本功卡的人称二选一是硬约束）与角色称呼（真名映射的领地）。

设置键 ``narration.style_seed``：空串=开（每次规划随机抽，默认）；``off``=关
（M0 对拍的基线侧用）；其它任意串=钉死该值（确定性抽取，跨次复现同一声口，
评测/复盘用）。
"""

from __future__ import annotations

import hashlib
import random

SEED_OFF = "off"

SEED_PREFIX = "风格种子（本片声口倾向，与既有约束冲突时以既有约束为准）："

# 声口抽样空间：六种互相正交的叙事姿态。每条只给「倾向」，不与基本功卡
# （人称/剧透/数字出口）、叙事合同（结构）、母题配方（节拍）争权。
SEED_SPACE: dict[str, str] = {
    "cold_eye": "叙述保持克制白描，情绪藏在事实陈述里，评价点到即止，让冲突自己说话。",
    "heated": "叙述者像入局的评论员：敢下判断、情绪浓度高、点评更密；判断须有台词依据，不编造。",
    "suspense_weave": "倒叙视角敢用，每段收口留半句钩子；反转前的信息克制释放，先果后因。",
    "closeup": "多写人物微表情与处境细节，把镜头怼到人物脸上讲；少宏大评述，多具体小动作。",
    "wry": "叙述带一点冷幽默与反讽，正话反说点到即止；不贫嘴不堆段子，冲突场合严肃如常。",
    "chronicle": "像编年史官铺因果链：重逻辑链条与前后呼应，情绪让位于事理。",
}

_SETTINGS_KEY = "narration.style_seed"

# id → 中文短名（方案卡声口徽标用）。展示名随 plan_data 落库（同 angle 先例）；
# 稳定 id 留在 trace（style_seed 字段）供复现。
SEED_NAMES: dict[str, str] = {
    "cold_eye": "克制白描",
    "heated": "热评入局",
    "suspense_weave": "悬念倒叙",
    "closeup": "贴身近景",
    "wry": "冷幽默",
    "chronicle": "编年史笔法",
}


def label_of(settings: dict[str, str]) -> str:
    """本任务已注入的声口中文名；种子关/未注入回空串（方案卡跳过徽标）。

    只读 ``_style_seed_id``（_inject_run_settings 落的），**不重新抽样**——
    重抽会让同一次规划的每个方案各拿各的声口，片内连贯性就没了。
    """
    return SEED_NAMES.get(str(settings.get("_style_seed_id") or ""), "")


def resolve(settings: dict[str, str]) -> tuple[str, str]:
    """按设置解析种子，返回 (id, 注入文本)；关闭时 ("", "")。

    空串=随机抽一次（产品默认，同一次规划共用一个种子——片内声口连贯）；
    ``off``=关（对拍基线）；其它串=按串哈希确定性抽取（跨次复现同一声口）。
    """
    value = str(settings.get(_SETTINGS_KEY) or "").strip()
    if value == SEED_OFF:
        return "", ""
    if value == "":
        seed_id = random.choice(sorted(SEED_SPACE))
    else:
        # 稳定哈希（内建 hash 对字符串跨进程随机化，不能用于复现语义）
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()
        seed_id = sorted(SEED_SPACE)[int(digest, 16) % len(SEED_SPACE)]
    return seed_id, f"{SEED_PREFIX}{SEED_SPACE[seed_id]}"


def merge(directives: str, seed_text: str) -> str:
    """把种子并进风格指令串：各占一行，互不吞并；两侧都空则回空串。"""
    directives = directives.strip()
    seed_text = seed_text.strip()
    if not seed_text:
        return directives
    if not directives:
        return seed_text
    return f"{directives}\n{seed_text}"
