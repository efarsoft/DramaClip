"""模式词汇表：模式的唯一清单家（ModePolicy 注册表）与派生集合。

为什么住在 engines：模式是领域词汇，不是 RPC 词汇——选题/裁决/审计/规划执行
（flows）都要按它分流，api 只有受理校验需要读它。改模式名只动这里；消费方
（api/narration 的受理校验、export_audit、前端契约对表）各自单向引入。

加/下线一个模式 = 改一行注册 policy：SUPPORTED/_NO_TTS/_NARRATION/_SCRIPT_DRIVEN
四张表全部由注册行派生，不再各自手抄（手抄漏条目的漂移实证——2026-10-16 规格
§1.1，那次漏的是高光混剪；教训是表越多越会漏，一张注册表没有第二处可漏）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: 模式卡名称字数上限（模板写入校验与 API 读端校验共用一份）。
LABEL_MAX_CHARS = 20
#: 模式卡副标题字数上限。
DESC_MAX_CHARS = 60


@dataclass(frozen=True)
class ModePolicy:
    """单模式的全部注册策略。

    ``tts``：要不要配音（TTS 缺位=纯剪辑/字幕流）。零文案历史上与「无 TTS」
    同值（无配音 ⇔ 无旁白槽位，_ZERO_COPY_MODES 仍是别名不另立第四张表）。
    ``script_driven``：这条方案的时间轴**不是** (mode, 取材集) 的纯函数——
    剧本由模型按角度现写（script_driver.script_dialogue_plan），成稿**前**的
    取材重叠意图闸（_reject_same_episode_sibling）对它无效，只能等剧本 plan
    出来后再量（plan_runner 的 _warn_high_overlap：高重叠仅警告保留）。
    ``builder`` / ``audit`` / ``post_build``：规则编排入口、结构审查入口与编排后
    处理的名字；pipeline 与 mode_audit 按注册表查表，不再按模式写 if 分支。
    ``l0`` / ``l1`` / ``l1_rules`` / ``l2``：模式的 L0 硬规则、L1 质量维度、L1 结构
    规则与 L2 建议规则 id——规则 id 与 mode_audit / quality_gate 共用一份。
    ``costs``：成本参数键与默认值（只作成本参考，不是质量或失败判据）。
    ``episode_intros``：每集是否有承接导语；``order_exempt_promo``：按设计重排的
    交付形态（同集倒序审查豁免）；``task_scoped``：是否接交付形态轴。
    """

    name: str
    tts: bool
    script_driven: bool
    builder: str = ""
    audit: str = ""
    post_build: str = ""
    l0: tuple[str, ...] = ()
    l1: tuple[str, ...] = ()
    l1_rules: tuple[str, ...] = ()
    l2: tuple[str, ...] = ()
    costs: dict[str, str] = field(default_factory=dict)
    episode_intros: bool = False
    order_exempt_promo: tuple[str, ...] = ()
    task_scoped: bool = True
    brief_keys: tuple[str, ...] = ()
    variant_axis: str = "angles"
    slot_layout: str = ""
    bgm_default: bool = True
    sidechain_ratio: int = 6
    key_dialogue: bool = False
    dual_person_rule: bool = False


_COMMON_L0 = ("MODE_EMPTY_TIMELINE", "MODE_NONPOSITIVE_DURATION")
_COMMON_L2 = ("MODE_ORDER_INVERTED",)
_ALL_QUALITY_DIMS = ("Q1", "Q2", "Q3", "Q4", "Q5")
_PAIR_COSTS = {
    "narration.cost.dual_max_scenes": "5",
    "narration.cost.talk_min_s": "4.0",
    "narration.cost.talk_max_s": "10.0",
    "narration.cost.raw_max_s": "5.0",
}

# 注册顺序 = SUPPORTED_MODES 顺序（推荐菜单/方案卡按此序出）。
_MODE_SPECS: tuple[ModePolicy, ...] = (
    ModePolicy(
        "raw_clip",
        tts=False,
        script_driven=False,
        builder="_build_raw_clip",
        audit="_audit_raw_clip",
        l0=(*_COMMON_L0, "MODE_RAW_NOT_ORIGINAL"),
        l1=("Q1", "Q4", "Q5"),
        l2=(*_COMMON_L2, "MODE_RAW_DIALOGUE_GAP"),
        order_exempt_promo=("pull_new", "retain"),
        variant_axis="storyline",
        bgm_default=False,
    ),
    # 高光混剪（highlight_cut）并入纯原片剪辑（raw_clip 单入口，5 秒均切取消）；
    # 现以 raw_clip 的出片模板卡「跨集高光混剪」回归（见最终方案 §3.9.1），不占独立模式。

    ModePolicy(
        "intro_narration",
        tts=True,
        script_driven=False,
        builder="_build_intro",
        audit="_audit_intro",
        l0=(*_COMMON_L0, "MODE_INTRO_SLOT_MISSING"),
        l1=_ALL_QUALITY_DIMS,
        l2=(*_COMMON_L2, "MODE_INTRO_NO_CTA"),
        brief_keys=("brief.intro_hook", "brief.cta_intro"),
    ),
    ModePolicy(
        "cross_narration",
        tts=True,
        script_driven=False,
        builder="_build_cross",
        audit="_audit_cross",
        post_build="_refresh_cross",
        l0=_COMMON_L0,
        l1=_ALL_QUALITY_DIMS,
        l2=(*_COMMON_L2, "MODE_CROSS_NOT_ALTERNATING"),
        brief_keys=(
            "brief.cross_bridge",
            "brief.cta_cross",
            "brief.role_identity",
            "brief.role_pressure",
            "brief.role_twist",
            "brief.role_consequence",
            "brief.role_cliffhanger",
        ),
        slot_layout="cross",
    ),
    # 超短悬念版（ultra_short_hook）合并进剧情解说（dialogue_narration）：三拍几何与
    # 30s/15s 预算删除，形态由 dialogue_narration 的出片模板卡「单冲突高密版」承接；
    # 存量方案行保留可读可渲染。
    ModePolicy(
        "dialogue_narration",
        tts=True,
        script_driven=True,
        audit="_audit_dialogue",
        l0=(*_COMMON_L0, "MODE_DIALOGUE_EPISODE_SHIFT"),
        l1=_ALL_QUALITY_DIMS,
        l2=_COMMON_L2,
        brief_keys=("brief.dialogue_focus",),
        bgm_default=False,
    ),
    ModePolicy(
        "full_narration",
        tts=True,
        script_driven=False,
        builder="_build_full",
        audit="_audit_full",
        l0=_COMMON_L0,
        l1=_ALL_QUALITY_DIMS,
        l2=(*_COMMON_L2, "MODE_FULL_ORIGINAL_ISLAND"),
        costs={"narration.cost.full_max_scenes": "8"},
        brief_keys=(
            "brief.role_identity",
            "brief.role_pressure",
            "brief.role_deal",
            "brief.role_twist",
            "brief.role_consequence",
            "brief.role_advance",
            "brief.role_cliffhanger",
            "brief.cta_full",
        ),
        slot_layout="full",
        sidechain_ratio=4,
        key_dialogue=True,
    ),
    # 字幕金句流（subtitle_flow）下线，现以 raw_clip 的出片模板卡「金句大字」
    # 回归（见最终方案 §3.9.2）：不占独立模式，靠字幕预设与分序拼贴出片。
    ModePolicy(
        "dual_host_chat",
        tts=True,
        script_driven=False,
        builder="_build_dual_host",
        audit="_audit_dual_host",
        l0=(*_COMMON_L0, "MODE_DUAL_SINGLE_VOICE"),
        l1=_ALL_QUALITY_DIMS,
        l1_rules=("MODE_DUAL_NO_EVIDENCE", "MODE_DUAL_NOT_DUCKED"),
        l2=(*_COMMON_L2, "MODE_DUAL_NOT_ALTERNATING"),
        costs=_PAIR_COSTS,
        brief_keys=(
            "brief.dual_open",
            "brief.dual_respond",
            "brief.dual_probe",
            "brief.cta_dual",
        ),
        dual_person_rule=True,
    ),
    ModePolicy(
        "inner_monologue",
        tts=True,
        script_driven=False,
        builder="_build_monologue",
        audit="_audit_monologue",
        l0=(*_COMMON_L0, "MODE_MONO_MULTI_VOICE"),
        l1=_ALL_QUALITY_DIMS,
        l2=_COMMON_L2,
        costs=_PAIR_COSTS,
        brief_keys=(
            "brief.mono_open",
            "brief.mono_climax",
            "brief.mono_push",
            "brief.cta_mono",
        ),
    ),
    # 2026-12-07 补位：九模式里唯一缺的转化型素材（涨粉/停留都有，转化没有）。
    # 确定性编排（连续集窗口），不跑选题模型——K 条由 _binge_variants 按窗口切。
    ModePolicy(
        "long_story",
        tts=True,
        script_driven=False,
        builder="_build_long_story",
        audit="_audit_long_story",
        l0=(
            *_COMMON_L0,
            "MODE_LONG_EPISODE_INTERLEAVED",
            "MODE_LONG_EPISODE_SKIPPED",
            "MODE_LONG_INTRO_MISSING",
        ),
        l1=("Q1", "Q2", "Q4", "Q5"),
        l2=(
            *_COMMON_L2,
            "MODE_LONG_TOO_SHORT",
            "MODE_LONG_NO_ORIGINAL",
            "MODE_LONG_NO_CLOSING_HOOK",
        ),
        costs={
            "narration.cost.long_max_episodes": "3",
            "narration.cost.long_peaks_per_episode": "3",
            "narration.cost.long_peak_max_s": "8.0",
            "narration.cost.long_intro_s": "5.0",
        },
        brief_keys=("brief.long_intro_first", "brief.long_intro_next"),
        episode_intros=True,
        task_scoped=False,
        variant_axis="windows",
        bgm_default=False,
    ),
)

MODE_POLICIES = _MODE_SPECS
ModeSpec = ModePolicy
SUPPORTED_MODES = tuple(spec.name for spec in _MODE_SPECS)

# 与 TTS 合成并行的两组：剧情解说已由 LLM 剧本驱动，每段都要配音，不再属"无 TTS"。
# 2026-12-07 字幕金句流下线后，这一组只剩纯原片剪辑一个（它是唯一真正零 LLM 的）。
_NO_TTS_MODES = frozenset(spec.name for spec in _MODE_SPECS if not spec.tts)
# 零文案模式（=_NO_TTS_MODES）：没有旁白槽位，母题/钩子/句式约束无处落地——
# 选题换零文案专用提示词（只挑跨集冲突链并命名，_REEL_SYSTEM_PROMPT），失败回落
# 单集锚定（_deterministic_variants）。2026-10-20 业主裁决：单集锚定当主路线不
# 合适——吸引力在跨集因果链。
_ZERO_COPY_MODES = _NO_TTS_MODES

# 会产出旁白槽位、因而读 `settings["_style_directives"]` 的模式（copywriter /
# scriptwriter 两侧都只往解说槽位里塞风格指令）。派生自注册表，绝不另立
# 第四份手抄模式清单——纯剪辑作业连口味层的答案都无人可读，不该为它付选题往返。
_NARRATION_MODES = frozenset(SUPPORTED_MODES) - _NO_TTS_MODES

# 剧本驱动的唯一模式（dialogue_narration）。2026-09-12 裁决之后**各模式都能在
# 一条方案里跨集取画面**（Task 3c 的 casting 层给六个规则编排器补上了集身份），
# 所以这个集合不再表示"只有它能跨集"——那是一句已经作废的话，留着它就是留下一句
# 关于代码的假话。它现在只表示：时间轴不是 (mode, 取材集) 的纯函数（见 ModePolicy）。
_SCRIPT_DRIVEN_MODES = frozenset(spec.name for spec in _MODE_SPECS if spec.script_driven)

# 逐槽填词的六个模式：产旁白槽位、且时间轴是 (mode, 取材集) 的纯函数。槽位 brief
# 是它们身上唯一可被「出片模板卡」改写的东西（mode_templates.VARIANT_BASES 另含
# 剧情解说的编剧重点卡 brief.dialogue_focus）：纯原片剪辑没有旁白可写，剧情解说的
# 文案由编剧提示词现写但不逐槽填词。
SLOT_FILLED_MODES = _NARRATION_MODES - _SCRIPT_DRIVEN_MODES

# 原声对白承担主要叙事的模式：解说稿里会大量无引号转述角色对话，人称、问号密度、
# 句长等“旁白散文”启发式不能按纯解说口径判。有效增量也以旁白桥是否补足因果为主，
# 不套用评论型模式的观点句占比；详细判官报告仍保留，只不升级成质量门警告。
DIALOGUE_DRIVEN_MODES = frozenset({"dialogue_narration", "dual_host_chat"})

#: 原声回合/长段原声戏承担主叙事，解说槽主要是钩子、桥接和 CTA 的模式。
#: 增量判官仍逐句留痕，但“观点句密度/长片最少增量句”只作诊断，advisory 不升级成
#: 质量警告；用户显式开 strict、复述失败或外部事实无依据时仍按硬问题处理。
ORIGINAL_LED_BRIDGE_MODES = DIALOGUE_DRIVEN_MODES | {"intro_narration"}


def task_scoped(mode: str) -> bool:
    """交付物形态轴（投流切片/结尾钩子片/二创回顾）是否对该模式生效。

    长剧情不接形态轴：它的变体轴是「换一段集」，三形态语义与「连续三集、集号
    顺序唯一骨架」冲突。纯原片剪辑 2026-12-23 起**接回**形态轴：形态决定怎么剪
    同一条故事线（投流切片=最强冲突链+爆点前置、结尾钩子片=时间序收在悬念、
    二创回顾=跨集高光按分降序），不再按形态重复出同一条片。plan_runner 的
    `_task_axis_for` 与 mode_meta 的卡片标记都从这里取判据，两处不再各写一遍。
    """
    return policy_of(mode).task_scoped


def expected_copy_source(mode: str) -> str:
    """该模式的方案文案应当来自哪里：``llm_script``（LLM 成稿）或 ``rule``（规则预算）。

    「模式 → 来源」的唯一判定接口：verify_modes 与方案卡徽章都从它取判据，不许
    另立第二份手抄模式表。
    """
    return "rule" if policy_of(mode).tts is False else "llm_script"


def spec_of(mode: str) -> ModePolicy:
    """查单模式注册项；未知模式 KeyError（受理校验在 api 层先行，不该走到这）。"""
    for spec in _MODE_SPECS:
        if spec.name == mode:
            return spec
    raise KeyError(f"未知模式：{mode}")


policy_of = spec_of
