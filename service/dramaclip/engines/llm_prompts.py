"""可编辑 LLM 提示词登记表：默认值仍在各引擎模块，settings 只存覆盖。

键即 settings 表键（`prompt.*`）；重置 = 删除该键。新增可编辑提示词在
SPECS 登记一行，引擎函数以 `system_override` 取覆盖、模块常量兜底。

默认值按「模块路径 + 属性名」延迟取：本模块被各引擎 import，若在模块顶层
反过来 import 引擎就成环（mypy 判不出类型、运行时靠 import 顺序侥幸过关）。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable

# 提示词原样进每一次 LLM 往返：不设上限等于让人一键撑爆上下文预算
MAX_PROMPT_CHARS = 20_000

# 链路阶段：提示词页左栏按它分组，组序即本元组顺序，「其他」永远在末尾。
# 是提示词的属性，不是展示偏好——前端硬编码 key→组就是第二处真相，加到第 12 条必分叉。
STAGES = ("analysis", "angles", "writing", "publish", "review")


class PromptSpec:
    def __init__(
        self,
        key: str,
        title: str,
        description: str,
        default_getter: Callable[[], str],
        *,
        stage: str | None = None,
    ) -> None:
        self.key = key
        self.title = title
        self.description = description
        self.default_getter = default_getter
        self.stage = stage

    @property
    def default(self) -> str:
        return self.default_getter()



def _default(module: str, name: str) -> Callable[[], str]:
    """延迟到读取时再 import：登记处因此不需要认识任何引擎模块。"""

    def read() -> str:
        return str(getattr(importlib.import_module(module), name))

    return read


SPECS: list[PromptSpec] = [
    # description 是给人看的「何时跑 + 管什么 + 改坏会怎样」——引擎中心提示词页
    # 的卡片正文只显示它，原文收进「查看全文」。所以每条都要说清后果，不写空话。
    PromptSpec(
        "prompt.genre_system",
        "题材分类",
        "每集分析都跑一次，判定该集主导题材（判不出自动降级关键词）；改坏会把剧分错类，选题重点和模式推荐全跟着偏。",
        _default("dramaclip.engines.semantic.genre", "_SYSTEM_PROMPT"),
        stage="analysis",
    ),
    PromptSpec(
        "prompt.conflict_system",
        "冲突打分",
        (
            "每集分析都跑一次，逐场景打 0–100 冲突分，决定选料排序；"
            "改坏会让高光段落排到后面，成片开头变平。"
        ),
        _default("dramaclip.engines.semantic.conflict", "_SYSTEM_PROMPT"),
        stage="analysis",
    ),
    PromptSpec(
        "prompt.angles_system",
        "选题角度",
        (
            "生成方案时每个模式跑一次，选 K 条卖点互异的取材角度；"
            "改坏会让 K 条方案撞点，等于同一段素材放几遍。"
        ),
        _default("dramaclip.engines.narration.angles", "_SYSTEM_PROMPT"),
        stage="angles",
    ),
    PromptSpec(
        "prompt.scriptwriter_system",
        "剧情解说·结构指令",
        (
            "剧本链每次写稿都拼在开头，规定 JSON 格式与段数、时间轴（手艺底线在下面那张卡）；"
            "改坏会让稿件结构不合规，解析失败或时长失控。"
        ),
        _default("dramaclip.engines.narration.scriptwriter", "_STRUCTURE_PROMPT"),
        stage="writing",
    ),
    PromptSpec(
        "prompt.scriptwriter_fundamentals",
        "解说基本功（编剧与填词共用）",
        "每条解说稿都拼上，管说书人视角、半句钩、导看全集等底线；改坏不是某条片子差，是所有片子一起掉味。",
        _default("dramaclip.engines.narration.scriptwriter", "FUNDAMENTALS"),
        stage="writing",
    ),
    PromptSpec(
        "prompt.copywriter_system",
        "逐槽填词·结构指令",
        "六种逐槽模式（片头/交叉/全片/双人/独白/长剧情导语）共用槽位契约；改坏会让槽位缺内容或串位，拼不成一条完整片。",
        _default("dramaclip.engines.narration.copywriter", "_COPY_STRUCTURE_DEFAULT"),
        stage="writing",
    ),
    PromptSpec(
        "prompt.flow_system",
        "整篇解说·结构指令",
        "整篇线（narration.flow_style）写稿时用，管结构与引用纪律；改坏会让引用失守——出现转写里没有的情节。",
        _default("dramaclip.engines.narration.flow_prompt", "FLOW_SYSTEM"),
        stage="writing",
    ),
    PromptSpec(
        "prompt.titles_system",
        "候选标题",
        "发布前生成 8 条标题、文案与话题时用；改坏要么标题党到被平台限流，要么平淡到没人点。",
        _default("dramaclip.engines.narration.titles", "_SYSTEM_PROMPT"),
        stage="publish",
    ),
    PromptSpec(
        "prompt.retell_system",
        "复述测试",
        "文案质检时用，让模型闭卷复述并找感受流卡点；改坏会让质检失灵——听不懂的稿子也能全绿。",
        _default("dramaclip.engines.narration.retell", "_SYSTEM_PROMPT"),
        stage="review",
    ),
    PromptSpec(
        "prompt.increment_system",
        "有效增量自检",
        (
            "文案质检时用，逐句判断内容有没有原剧之外的分析、观点、背景与延伸；"
            "改坏会把纯复述判成有效增量，或把有依据的观点误判成无增量。"
        ),
        _default("dramaclip.engines.narration.increment", "_SYSTEM_PROMPT"),
        stage="review",
    ),
    PromptSpec(
        "prompt.variant_scoring_system",
        "方案评分",
        "方案排序时用，六维打分只影响顺序、不参与门禁；改坏会让好方案排在后面，但不会挡你出片。",
        _default("dramaclip.engines.narration.variant_scoring", "_SYSTEM_PROMPT"),
        stage="review",
    ),
    PromptSpec(
        "prompt.overview_narrative",
        "剧集梗概",
        (
            "剧空间首屏的「一句话梗概 + 主线」用它，每部剧生成一次、分析变了才重算；"
            "改坏最容易让模型给没名字的角色起名或补因果——那些编造会直接摆在第一屏。"
        ),
        _default("dramaclip.engines.narration.bible_narrative", "SYSTEM_PROMPT"),
        stage="analysis",
    ),
    # ---- 槽位 brief（B 批模式配置化）：逐槽填词的「每个槽写什么」。默认值仍是
    # 各编排器模块的具名常量；改坏会让该槽位跑偏——片头钩子改坏最贵（黄金 3 秒），
    # 收尾改坏会被审查器拦成不成句。每张卡都必须有槽位真的读它（死登记守卫在
    # tests/engines/narration/test_slot_briefs.py）：剧情解说的文案由编剧提示词
    # 现写、不逐槽填词，但它的编剧重点走 brief.dialogue_focus（注入解说风格要求）。
    PromptSpec(
        "brief.intro_hook",
        "片头钩子",
        (
            "片头解说开场槽：第一句必须是冲突/反差本体，第二句起可行为指令句式；"
            "改坏会让黄金 3 秒被氛围铺垫占掉，划走率直接上来。"
        ),
        _default("dramaclip.engines.narration.modes", "INTRO_HOOK_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cta_intro",
        "片头解说·收尾",
        "片头解说的收尾槽：一到两句留缺口、不剧透最大反转，导看可选；改坏会被审查器拦成收尾不成句。",
        _default("dramaclip.engines.narration.modes", "INTRO_CTA_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cross_bridge",
        "交叉解说·串联",
        "交叉解说原声片段之间的串联槽：承接上一幕、点两幕落差、留半句钩；改坏会让原声块之间各说各的。",
        _default("dramaclip.engines.narration.modes_w5", "CROSS_BRIDGE_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cta_cross",
        "交叉解说·收尾",
        "交叉解说收尾槽（扣反转的缺口）；改坏会被审查器拦成收尾不成句。",
        _default("dramaclip.engines.narration.story_contract", "CLOSING_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.dialogue_focus",
        "剧情解说·编剧重点",
        "剧情解说（含「单冲突高密版」模板卡）写稿时注入解说风格要求；改坏会让开场没钩子、铺背景或收尾泄底，整条片的吸引力一起掉。",
        _default("dramaclip.engines.narration.script_driver", "DIALOGUE_FOCUS_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_identity",
        "角色档·身份与目标",
        "交叉解说与全片解说共用的角色档：开篇定人定目标；改坏会让开头铺设定不讲人。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_IDENTITY"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_pressure",
        "角色档·压力",
        "角色档中段：写对手这步新增的压力；改坏会回头补前史、节奏垮掉。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_PRESSURE"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_deal",
        "角色档·交易",
        "角色档中段：写清谁手里的什么到了谁手里；改坏会让交易线变成空泛评价。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_DEAL"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_twist",
        "角色档·反转",
        "角色档反转位：写清谁翻了、翻之前观众以为是什么；改坏会把反转丢成一句结果。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_TWIST"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_consequence",
        "角色档·后果",
        "角色档收束位：写谁失去什么、代价落在谁身上；改坏会让结尾没有分量。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_CONSEQUENCE"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_advance",
        "角色档·推进",
        "角色档补环位：只补没讲透的一环；改坏会开始复述已讲信息。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_ADVANCE"),
        stage="writing",
    ),
    PromptSpec(
        "brief.role_cliffhanger",
        "角色档·悬念",
        "角色档悬念位：写此刻还悬着什么；改坏会提前揭答案、段与段之间没了牵引。",
        _default("dramaclip.engines.narration.story_contract", "_ROLE_BRIEF_CLIFFHANGER"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cta_full",
        "全片解说·收尾",
        "全片解说的收尾槽（默认文本与交叉解说收尾相同，但各改各的）；改坏会被审查器拦成收尾不成句。",
        _default("dramaclip.engines.narration.story_contract", "CLOSING_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.dual_open",
        "双人对谈·开场",
        "对谈 A 的开场槽：以没看过的人的身份抛真问题；改坏会变成解释剧情的播报腔。",
        _default("dramaclip.engines.narration.modes_p2", "DUAL_OPEN_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.dual_respond",
        "双人对谈·回应",
        "对谈 B 的回应槽：先答 A 的问题再收一句情绪；改坏会另起话题、一问一答散架。",
        _default("dramaclip.engines.narration.modes_p2", "DUAL_RESPOND_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.dual_probe",
        "双人对谈·追问",
        "对谈 A 的追问槽：顺着上一句追问、不给答案；改坏会把悬念答死。",
        _default("dramaclip.engines.narration.modes_p2", "DUAL_PROBE_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cta_dual",
        "双人对谈·收尾",
        "对谈 B 的收尾槽（下定论）；改坏会被审查器拦成收尾不成句。",
        _default("dramaclip.engines.narration.modes_p2", "DUAL_CTA_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.mono_open",
        "内心独白·开场",
        "独白开场槽：主角自己的第一人称「我」；改坏会退回第二人称代入或第三人称解说腔。",
        _default("dramaclip.engines.narration.modes_p2", "MONO_OPEN_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.mono_climax",
        "内心独白·高潮",
        "独白高潮槽（冲突分≥85）：一句话砸下去；改坏会让高潮段又长又平。",
        _default("dramaclip.engines.narration.modes_p2", "MONO_CLIMAX_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.mono_push",
        "内心独白·推进",
        "独白推进槽：讲忍让如何一点点失效；改坏会跳段、情绪断线。",
        _default("dramaclip.engines.narration.modes_p2", "MONO_PUSH_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.cta_mono",
        "内心独白·收尾",
        "独白收尾槽（态度反转落定、留缺口）；改坏会被审查器拦成收尾不成句。",
        _default("dramaclip.engines.narration.modes_p2", "MONO_CTA_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.long_intro_first",
        "长剧情·首集导语",
        "长剧情首集导语槽：一句话点这一集最狠的一步；改坏会让没看上一集的人跟不上。",
        _default("dramaclip.engines.narration.modes_p3", "LONG_INTRO_FIRST_BRIEF"),
        stage="writing",
    ),
    PromptSpec(
        "brief.long_intro_next",
        "长剧情·承接导语",
        "长剧情后续集导语槽：交代局面变化再点最狠一步；改坏会变成逐集复述。",
        _default("dramaclip.engines.narration.modes_p3", "LONG_INTRO_NEXT_BRIEF"),
        stage="writing",
    ),
]

SPEC_BY_KEY = {spec.key: spec for spec in SPECS}


def overrides_from(settings: dict[str, str]) -> dict[str, str]:
    """仅收集 SPECS 键的非空覆盖，供无 settings 的引擎函数透传。"""
    return {k: v for k, v in settings.items() if k in SPEC_BY_KEY and v}


def system_override(settings: dict[str, str], key: str) -> str | None:
    """settings 里的非空覆盖优先，否则返回 None（引擎用内置默认）。"""
    value = settings.get(key, "")
    return value if value else None


def current_text(settings: dict[str, str], key: str) -> str:
    """槽位 brief 的取值口（B 批模式配置化）：覆盖非空回覆盖，否则回登记表默认。

    编排器的 brief 全走这一个函数——任何调用点自读 settings 或直抄常量，都是
    第二条取值路径，会静默绕开用户的覆盖。
    """
    spec = SPEC_BY_KEY[key]
    value = settings.get(key, "")
    return value if value else spec.default

