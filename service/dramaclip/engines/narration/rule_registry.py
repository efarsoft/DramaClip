"""规则注册表：提示词原文、默认等级与关联审查项收在一处。

每条规则一份只读定义；提示词组装从这里的 text 取原文，审查 finding 的
默认等级也从这里取（见 rule_severity），同一 id 不允许出现两种互相矛盾
的等级——冲突由一致性门禁在测试期暴露。

等级 → 消费端后果（同一 severity 在三个消费端后果不同，改等级前先看这张表）：
- 生成链 audit_script：hard 违规 → 拒稿重掷一轮（带 prompt 原句与违例明细）；
  soft → 进 trace / 回喂名单才回喂。
- 质量门 quality_gate（L1）：hard → quality_hold（人工「强制导出」可放行）；
  untested → 默认不放行（评分不可用类除外）。
- copy_audit / conversion：hard → grade 落 draft → 导出守卫拦（L0 blockers，任何开关不可绕）。
- 正向吸引力规则（payoff_land / info_gap_used / line_hook）：只有教学文本，无 finding、
  不进任何 L1——故意不写代码检查。
"""

from __future__ import annotations

from dataclasses import dataclass

from dramaclip.engines.narration.copy_limits import CORE_MOTIF_CAP, QUESTION_ENDING_CAP

_CN_COUNT = {
    1: "一",
    2: "两",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
    7: "七",
    8: "八",
    9: "九",
    10: "十",
}


def cn_count(n: int) -> str:
    return _CN_COUNT.get(n, str(n))


@dataclass(frozen=True)
class Rule:
    """一条规则的定义：id、适用范围、默认等级、原文与关联审查项。"""

    id: str
    scope: tuple[str, ...]
    severity: str
    text: str = ""
    fix_hint: str = ""
    finding_ids: tuple[str, ...] = ()
    label: str = ""


RULES: dict[str, Rule] = {
    "no_same_ending_adjacent": Rule(
        id="no_same_ending_adjacent",
        scope=("*",),
        severity="soft",
        text="相邻段禁止同款收尾；同稿关键词、句式与悬念类型不得机械复读",
        finding_ids=("NARR_PHRASE_MONOTONY",),
    ),
    "adjacent_episode_jump": Rule(
        id="adjacent_episode_jump",
        scope=("*",),
        severity="soft",
        text=(
            "换集优先取相邻集，大跨度跳集只许跳往确有关键爆点的集，"
            "且前集段尾必须把跨集因果说破，禁止无因果跳切；"
        ),
        finding_ids=("STRUCT_EPISODE_JUMP", "FUND_CROSS_EPISODE_BRIDGE"),
    ),
    "hook_concrete_contrast": Rule(
        id="hook_concrete_contrast",
        scope=("*",),
        severity="soft",
        text=(
            "hook 第一句必须同时立住两件事：我站谁（具体的人+处境/赌注）与"
            "凭什么（打破一个默认预期，让观众冒出「接下来怎么办」的问题）；"
            "预期差可从直接冲突、身份/地位反差、秘密/误会、倒计时/期限、"
            "身份揭示五处取，任选其一；只有冲突事件没有预期差"
            "（纯打脸/下跪/耳光式开场）不算钩子，禁上帝视角复盘，禁「他竟然…」式空泛悬念；"
        ),
        fix_hint="第一句同时立住「我站谁」与「凭什么」，别只堆冲突画面",
        finding_ids=("STRUCT_HOOK_FACT", "STRUCT_HOOK_ANCHOR", "FUND_HOOK_PAYOFF"),
    ),
    "question_ending_cap": Rule(
        id="question_ending_cap",
        scope=("*",),
        severity="soft",
        text=f"全稿以问号收尾的段至多{cn_count(QUESTION_ENDING_CAP)}个。",
        finding_ids=("NARR_SUSPENSE_QUOTA",),
    ),
    "core_motif_cap": Rule(
        id="core_motif_cap",
        scope=("*",),
        severity="soft",
        text=(
            "核心意象（数字+物件，如两千斤玄铁锅）"
            f"全稿至多完整点名{cn_count(CORE_MOTIF_CAP)}次，再提只讲它带来的新后果。"
        ),
        finding_ids=("NARR_IMAGE_QUOTA",),
    ),
    "info_gain": Rule(
        id="info_gain",
        scope=("*",),
        severity="hard",
        text=(
            "每段都要让信息、关系或风险真的变化；"
            "不得只调换原句顺序或替换修饰词重复同一事实，"
            "再提必须带新的后果、关系变化或情绪升级；"
        ),
        finding_ids=("FUND_LINE_DUPLICATE", "NARR_NO_INFO_GAIN"),
    ),
    "body_sensation_sparse": Rule(
        id="body_sensation_sparse",
        scope=("*",),
        severity="soft",
        text=(
            "连续的事件复述不超过四段，中间至少给一种可见变化（信息新增、关系反转、"
            "身份揭示、利益变化、情绪升级、风险逼近）；"
            "关键情绪转折处用环境、肢体体感或动作细节呈现，"
            "不设固定段落配额，不每段硬塞；禁直呼「愤怒/悲伤」这类情绪名词"
        ),
        fix_hint="在情绪转折处补一处可见变化或动作体感，不按段硬塞",
        finding_ids=("NARR_EMOTION_BEAT",),
    ),
    "json_only": Rule(
        id="json_only",
        scope=("*",),
        severity="hard",
        text="只输出 JSON，不要多余文字。",
        finding_ids=("STRUCT_JSON_ONLY",),
    ),
    "every_segment_episode": Rule(
        id="every_segment_episode",
        scope=("*",),
        severity="hard",
        text="每个片段都必须带 episode，一个都不能漏；",
        finding_ids=("STRUCT_EPISODE_REQUIRED",),
    ),
    "time_within_transcript": Rule(
        id="time_within_transcript",
        scope=("*",),
        severity="hard",
        text=(
            "start 与 end 取自选段表里那些真实存在的段（按号落位），"
            "不得越过该集上界；end 允许跨到下一集（跨集段按集裁窗），"
            "但同一段不要连跨两集以上；"
        ),
        finding_ids=("STRUCT_TIME_BOUNDS", "STRUCT_SEGMENT_CROSSES_EPISODE"),
    ),
    "timeline_sorted_no_overlap": Rule(
        id="timeline_sorted_no_overlap",
        scope=("*",),
        severity="hard",
        text="同集内按时间递增且互不重叠；",
        finding_ids=("STRUCT_NON_OVERLAP",),
    ),
    "no_spoiler_climax": Rule(
        id="no_spoiler_climax",
        scope=("*",),
        severity="hard",
        text=(
            "最大反转的谜底与人物结局留在全片之外："
            "结果可以先摔给观众看（她当众撕婚书、他跪在雨里），"
            "但「为什么」和「后来」只留缺口、不给答案；"
            "禁空喊关注/点赞/收藏/二维码；"
        ),
        finding_ids=("STRUCT_CTA_FORBIDDEN",),
    ),
    "cta_three_part": Rule(
        id="cta_three_part",
        scope=("*",),
        severity="soft",
        text=(
            "cta 是可选项，不强制：多数题材靠剧情、故事性与吸引力让人自己点进去，"
            "收尾自然停在悬念或情绪最高点就成立，不必加导看口播；"
            "确实需要（连播、合集这类要指路的形态）才写，"
            "写了要承接本段情绪、导看动作单独成句、话术随情绪变化，禁固定模板复读；"
            "收尾停在情绪最高点的具体悬念上（例：她这口委屈，憋到第三十八集才吐出来）——"
            "按本段情绪选一档句式骨架：悬念未揭（未出的结果悬着：那封信到底是谁送的，还没人知道）／"
            "憋屈待爆（情绪憋到临界：她这一巴掌，迟早要还回来）／"
            "爽点回甘（刚落的爽回扣一句：这一桌，她掀的是婚，也是十年的委屈）。"
            "确实要指路，就用与情绪同频的一句话，禁「点击左下角」式模板句复读"
        ),
        fix_hint="CTA 可选；写了才需导看动作单独成句并承接本段情绪",
        finding_ids=(
            "STRUCT_CTA_THREE_PART",
            "COPY_CTA_NOT_STANDALONE",
            "MODE_INTRO_NO_CTA",
        ),
    ),
    "payoff_land": Rule(
        id="payoff_land",
        scope=("*",),
        severity="soft",
        text=(
            "承诺的爽/痛必须落到可感知的具体结果（谁得到了什么、谁失去了什么），"
            "不许停在「他愣住了」这类空反应"
        ),
        fix_hint="把空反应换成落地结果：谁得到了什么、谁失去了什么",
    ),
    "info_gap_used": Rule(
        id="info_gap_used",
        scope=("*",),
        severity="soft",
        text=(
            "有机会就用信息差：「观众知道角色不知道」或反之，"
            "并让这个差制造一次错位反应（角色自信地走向陷阱 / 观众提前捏汗）"
        ),
        fix_hint="把信息差落到一次错位反应上：角色自信地走向陷阱 / 观众提前捏汗",
    ),
    "line_hook": Rule(
        id="line_hook",
        scope=("*",),
        severity="soft",
        text=(
            "段尾停在半拍上（剑落一半/身份将出口），下一句才有揭晓——"
            "不许把事件讲圆再收"
        ),
        fix_hint="段尾停在半拍上，下一句才揭晓，别把事件讲圆再收",
    ),
    "speaker_tag_realname": Rule(
        id="speaker_tag_realname",
        scope=("*",),
        severity="soft",
        text=(
            "台词前的[角色X]只是声纹标签，说明「谁在说话」，不是名字也不是称呼："
            "写文案时用「剧里怎么喊人」里给的词，那一集没有这个词就用「那人/她/对方」，"
            "不许自己起名，也不许把标签写进正文；"
        ),
        finding_ids=("FUND_SPEAKER_RESOLVE", "COPY_SPEAKER_RESOLVE"),
    ),
    "verbatim_quote": Rule(
        id="verbatim_quote",
        scope=("*",),
        severity="soft",
        text=(
            "关键台词可原样引用（加引号）增强真实感，但引号里必须是原台词逐字，"
            "不许自编台词或改写后加引号；"
        ),
        fix_hint="引号里只放转写原句；拿不准原话就去掉引号改为转述",
        finding_ids=("FUND_QUOTE_GROUNDED",),
    ),
    "metanarrative": Rule(
        id="metanarrative",
        scope=("*",),
        severity="hard",
        text=(
            "禁元叙述（零容忍）：解说员在讲故事不在讲文件——"
            "「第X集」「画面里」「镜头」「素材」这类字眼一个不许有，"
            "观众不该意识到这是被剪出来的视频。"
        ),
        finding_ids=("FUND_NO_METANARRATIVE", "COPY_NO_METANARRATIVE"),
    ),
    "numerals_cn": Rule(
        id="numerals_cn",
        scope=("*",),
        severity="hard",
        text=(
            "数字一律写中文（两千斤/八年/四十七块）："
            "「2,000斤」是报表写法，配音念出来全毁。"
        ),
        finding_ids=("FUND_NUMERALS_CN", "COPY_NUMERALS_RESIDUE"),
    ),
    "person_consistent": Rule(
        id="person_consistent",
        scope=("*",),
        severity="soft",
        text="人称二选一并全篇统一，禁止中途切换。",
        finding_ids=("FUND_PERSON_CONSISTENT",),
    ),
    "no_fabrication": Rule(
        id="no_fabrication",
        scope=("*",),
        severity="soft",
        text=(
            "关键事件、人物、关系与结局必须来自给定转写，禁止编造转写外的设定或改动事实；"
            "人物情绪、动机、心理活动和过程衔接可做合理演绎补写；"
        ),
        finding_ids=("FUND_NO_FABRICATION", "FUND_EPISODE_OUT_OF_PACK"),
    ),
    "anchor_from_transcript": Rule(
        id="anchor_from_transcript",
        scope=("*",),
        severity="soft",
        text="真实锚点（年份/金额/物件/称呼）只能原样摘自转写，转写里没有就少写，禁止为凑数发明",
        finding_ids=("FUND_NO_INVENTED_ANCHOR",),
    ),
    "characters_recognizable": Rule(
        id="characters_recognizable",
        scope=("*",),
        severity="soft",
        text=(
            "每个出场的人都要让观众认得出来（身份或关系随出场带一句）；"
            "同一人物全稿只用一个写法；人物要有当下欲望、顾虑或一丝矛盾，不做纯工具人"
        ),
        finding_ids=("FUND_PERSON_INTRO_ONCE", "FUND_PERSON_INTRO_CARRIED", "FUND_CAST_DRIFT"),
    ),
    "lines_cover_all_slots": Rule(
        id="lines_cover_all_slots",
        scope=("*",),
        severity="hard",
        text="lines 必须覆盖全部槽位 id；",
        finding_ids=("COPY_COVER_ALL_IDS",),
    ),
    "slot_contract": Rule(
        id="slot_contract",
        scope=("*",),
        severity="soft",
        text=(
            "文案必须完成该槽位的「要做的事」，不得答非所问；"
            "每槽写成完整口播句，不输出四字标签或半截残句；"
        ),
        finding_ids=("COPY_DOES_THE_JOB",),
    ),
    "safe_zone": Rule(
        id="safe_zone",
        scope=("subtitle_export",),
        severity="advisory",
        fix_hint="字幕带底进入平台底部互动区只提示，不移动字幕、不拦交付",
        finding_ids=("safe_zone",),
        label="字幕安全区",
    ),
}


FINDING_SEVERITY: dict[str, str] = {
    "COPY_COVER_ALL_IDS": "hard",
    "COPY_DOES_THE_JOB": "soft",
    "COPY_NO_METANARRATIVE": "hard",
    "COPY_NUMERALS_RESIDUE": "hard",
    "COPY_SENTENCE_LENGTH": "hard",
    "COPY_SPEAKER_RESOLVE": "soft",
    "FUND_CAST_DRIFT": "soft",
    "FUND_CROSS_EPISODE_BRIDGE": "soft",
    "FUND_EPISODE_OUT_OF_PACK": "soft",
    "FUND_HOOK_PAYOFF": "soft",
    "FUND_LINE_DUPLICATE": "hard",
    "FUND_NO_FABRICATION": "soft",
    "FUND_NO_INVENTED_ANCHOR": "soft",
    "FUND_NO_METANARRATIVE": "hard",
    "FUND_NUMERALS_CN": "soft",
    "FUND_PERSON_CONSISTENT": "soft",
    "FUND_PERSON_INTRO_CARRIED": "soft",
    "FUND_PERSON_INTRO_ONCE": "soft",
    "FUND_QUOTE_GROUNDED": "soft",
    "FUND_SPEAKER_RESOLVE": "soft",
    "MODE_CROSS_NOT_ALTERNATING": "soft",
    "MODE_DIALOGUE_EPISODE_SHIFT": "hard",
    "MODE_DUAL_NOT_ALTERNATING": "soft",
    "MODE_DUAL_NOT_DUCKED": "soft",
    "MODE_DUAL_NO_EVIDENCE": "soft",
    "MODE_DUAL_SINGLE_VOICE": "hard",
    "MODE_EMPTY_TIMELINE": "hard",
    "MODE_FULL_ORIGINAL_ISLAND": "soft",
    "MODE_INTRO_NO_CTA": "soft",
    "MODE_INTRO_SLOT_MISSING": "hard",
    "MODE_LONG_EPISODE_INTERLEAVED": "hard",
    "MODE_LONG_EPISODE_SKIPPED": "hard",
    "MODE_LONG_INTRO_MISSING": "hard",
    "MODE_LONG_NO_CLOSING_HOOK": "soft",
    "MODE_LONG_NO_ORIGINAL": "soft",
    "MODE_LONG_TOO_SHORT": "soft",
    "MODE_MONO_MULTI_VOICE": "hard",
    "MODE_NONPOSITIVE_DURATION": "hard",
    "MODE_ORDER_INVERTED": "soft",
    "MODE_RAW_DIALOGUE_GAP": "soft",
    "MODE_RAW_NOT_ORIGINAL": "hard",
    "NARR_EMOTION_BEAT": "soft",
    "NARR_IMAGE_QUOTA": "soft",
    "NARR_NO_INFO_GAIN": "soft",
    "NARR_PHRASE_MONOTONY": "soft",
    "NARR_SUSPENSE_QUOTA": "soft",
    "RAW_HIGHLIGHT_EPISODE_DOMINANT": "soft",
    "RAW_HIGHLIGHT_SINGLE_EPISODE": "soft",
    "RAW_QUOTE_LABEL_MISSING": "soft",
    "RAW_QUOTE_NOT_GROUNDED": "soft",
    "STRUCT_COLD_OPEN": "soft",
    "STRUCT_CROSS_EPISODE_BRIDGE": "soft",
    "STRUCT_CTA_FORBIDDEN": "hard",
    "STRUCT_CTA_THREE_PART": "soft",
    "STRUCT_EPISODE_JUMP": "soft",
    "STRUCT_EPISODE_REQUIRED": "hard",
    "STRUCT_HOOK_ANCHOR": "soft",
    "STRUCT_HOOK_FACT": "soft",
    "STRUCT_JSON_ONLY": "hard",
    "STRUCT_NON_OVERLAP": "hard",
    "STRUCT_ORIGINAL_RUN": "soft",
    "STRUCT_SEGMENT_CROSSES_EPISODE": "soft",
    "STRUCT_TIME_BOUNDS": "hard",
}

#: 等级随命中形态变化的 finding（不在静态表里，由 finding_severity 直接判定）。
DYNAMIC_FINDING_IDS: frozenset[str] = frozenset({"COPY_CTA_NOT_STANDALONE"})

#: 只做教学、无 finding 的正向规则：
#: 它们只有提示词原文，故意不写代码检查（正则查不出「钩子的锐度」，只会误杀）；
#: 因此不算孤儿规则，不要求被 audit 的 prompt_quote 引用。
PROMPT_ONLY_RULES: frozenset[str] = frozenset({"payoff_land", "info_gap_used", "line_hook"})


def finding_severity(finding_id: str, *, glued: bool = False) -> str:
    """取审查 finding 的等级；审查调用点一律从这里读，不手写等级。

    glued 只用于 COPY_CTA_NOT_STANDALONE：CTA 黏在剧情后只剩一句时升为 hard。
    """
    if finding_id == "COPY_CTA_NOT_STANDALONE":
        return "hard" if glued else "soft"
    return FINDING_SEVERITY[finding_id]


def rule_severity(rule_id: str) -> str:
    """取规则默认等级；审查 finding 的等级从这里读，不在调用点另写一份。"""
    return RULES[rule_id].severity


def rule_texts() -> dict[str, str]:
    """提示词用的 key → 原文表（只收带原文的规则，safe_zone 不在提示词里）。"""
    return {key: rule.text for key, rule in RULES.items() if rule.text}
