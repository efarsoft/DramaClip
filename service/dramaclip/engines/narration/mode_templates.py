"""模式变体（0.2.9 C 批），对外统一叫「出片模板」：一张卡 = 基础模式 + 提示词槽位
覆盖 + 出片参数覆盖。

引擎身份仍走内置模式：出片链路按 `base_of()` 取基础模式分流（`PlanData.mode`、自检
表、渲染、导出审计全不认卡片 id），卡片只决定「叫什么、每个槽写什么、按什么配方出片」。
规划期 brief 覆盖叠在 settings 上（`ResolvedTemplate.layer`）；params 覆盖不经 layer，
由显式的「套用」动作写进 `projects.settings`（规划链 `_effective_settings` 已支持项目
覆盖）与（Path①）全局——切全局的项靠工厂基线快照支持「随时重置」。

能挂模板的基础模式 = 全部内置模式（`TEMPLATE_BASES`）。带可改提示词的七个
（`VARIANT_BASES` = 六个逐槽填词模式 + 剧本驱动的剧情解说）可改提示词；纯原片剪辑
只能靠 params/交付形态区分。一条卡必须至少有一项区别于基础模式，否则它就是复制品。

内置出片模板卡（`BUILTIN_TEMPLATES`）随代码发布、不可改不可归档；首张
内置卡是剧情解说的「单冲突高密版」（承接原 ultra_short_hook 的强钩子单冲突形态）。

数据住 settings 的 ``modes.templates_json``（与 ``modes.meta_json`` 同纪律：默认在
代码、库里只存用户造的东西；旧条目无 params 读作 ``{}``，无需迁移）。归档是软下架：
卡不再可选，历史方案照常按名渲染。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_vocab

SETTINGS_KEY = "modes.templates_json"
MAX_ACTIVE = 20
_ID_RE = re.compile(r"^t_[0-9a-f]{8}$")
#: 模板导出/导入的 schema 版本；导入时版本不符直接拒收。
EXPORT_SCHEMA_VERSION = 1

#: 出片模板能挂的全部基础模式。
TEMPLATE_BASES: frozenset[str] = frozenset(mode_vocab.SUPPORTED_MODES)

#: 出片模板可打包的真实设置键（值域即 config.py 里的全局默认键）。白名单之外一律
#: 拒收：密钥（``*_api_key``）、机器绝对路径（``export.output_dir``）、端点地址
#: （``*.base_url``）都不在列——挡的是「模板一导出/换机就泄密、就坏」。存引用与开关，
#: 绝不存凭证。
TEMPLATE_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "narration.variants_per_mode",  # 方案数 K
        "narration.style_id",  # 解说风格
        "subtitle.burn",  # 字幕烧录
        "subtitle.default_preset",  # 字幕预设（引用 subtitle_presets 的 id）
        "asr.engine",  # 转写引擎档位
        "tts.engine",  # 配音引擎
        "tts.voice",  # 音色（引用名，非密钥）
        "bgm.engine",  # BGM 来源
        "export.bgm",  # BGM 开关
        "export.encoder",  # 编码器
    }
)

#: 单值长度上限——模板值会写进 settings 并喂给出片链路，不设闸等于给了条无界通道。
MAX_PARAM_VALUE_CHARS = 64

#: 模板策略白名单：与出片编排真正读取的成本参数同键（规划期并入 layer 实生效）。
#: 值域是 (下限, 上限, 类型)；上下限只防喷，不是质量判据。
TEMPLATE_POLICY_KEYS: dict[str, tuple[float, float, str]] = {
    "narration.cost.long_max_episodes": (2, 5, "int"),
    "narration.cost.long_peaks_per_episode": (1, 10, "int"),
    "narration.cost.long_peak_max_s": (2, 30, "float"),
    "narration.cost.long_intro_s": (1, 15, "float"),
    "narration.cost.full_max_scenes": (1, 30, "int"),
    "narration.cost.dual_max_scenes": (1, 20, "int"),
    "narration.cost.talk_min_s": (1, 20, "float"),
    "narration.cost.talk_max_s": (1, 60, "float"),
    "narration.cost.raw_max_s": (1, 60, "float"),
}

#: 模板质量策略：允许覆盖阈值与 L2 劝告开关，L0/L1 规则不可关闭。
TEMPLATE_QUALITY_KEYS: frozenset[str] = frozenset({"hook_min_power", "advisory_off"})

#: 每个基础模式「真的会读」的 brief 卡 = 变体可覆盖的白名单。声明式，由
#: test_mode_templates 用覆盖差分实测钉住：改其中一个键，必须让该模式至少一条
#: 槽位变；不在表里的键对那个模式是死覆盖（改了不生效的假控件）。
BASE_BRIEF_KEYS: dict[str, tuple[str, ...]] = {
    policy.name: policy.brief_keys
    for policy in mode_vocab.MODE_POLICIES
    if policy.brief_keys
}

#: 能带 brief 覆盖的基础模式 = 「真的会读某张 brief 卡」的模式（六个逐槽填词 + 剧本驱动的
#: 剧情解说）。纯原片剪辑没有可改的提示词，只能靠 params/交付形态区分。
VARIANT_BASES: frozenset[str] = frozenset(BASE_BRIEF_KEYS)

#: 剧情解说编剧重点的默认文本（brief.dialogue_focus 的代码兜底，也是 llm_prompts 的默认源）。
DIALOGUE_FOCUS_BRIEF = (
    "把一段完整冲突讲清楚：开场先抛出最强冲突或反差，中段顺着因果推进、不跳步，"
    "结尾停在未解的悬念或情绪高点上；只讲转写里有的情节，不编造。"
)
#: 「单冲突高密版」模板卡覆盖：前 3 秒强钩子（高光前置）+ 一条主因果线 + 结尾硬悬念。
#: 调研收紧：爆点在前 1.5 秒的 3 秒完播 70%+，放第 5 秒只有 20%（光影联盟实测），
#: 原「3–8 秒」表述给了铺垫留后门的错觉，收紧为「前 3 秒内」。
DIALOGUE_FOCUS_DENSE_BRIEF = (
    "单冲突高密：前 3 秒内直接抛出最强钩子（把最有冲击力的瞬间或结果放到第一行，"
    "不做铺垫、不交代来龙去脉），只讲一条主因果线，砍掉支线与背景铺垫，"
    "句子短、信息密，结尾停在未解的硬悬念上。"
)
DIALOGUE_FOCUS_OPINION_BRIEF = (
    "观点角度：先立一句话主观点（要能一句话复述、落在人物选择上）；"
    "开场抛问题亮判断，不要先复述剧情；剧情只当证据，只留能证明观点的关键冲突与转折，"
    "不要按时间顺序逐动作复述，每段证据后跟一句判断或分析（动机、代价、反讽、对比、现实映射任选）；"
    "有资料包只引包内资料 id，无资料只写基于剧情的观点分析、不编外部事实；结尾回扣观点留悬念。"
)
#: 「盘点角度」模板卡覆盖：只盘点本剧的角色、名场面或反转。
DIALOGUE_FOCUS_LIST_BRIEF = (
    "本剧盘点：围绕本剧的角色、名场面或反转做盘点式解说（只盘点本剧，不编造别的剧目）；"
    "开场先抛最反差的盘点结论，中段一项一项给出原剧证据与一句判断，结尾收在态度或悬念上。"
)


#: 交付形态值域（与 protocol PromoTask 同形）：投流切片/结尾钩子片/二创回顾。
VALID_PROMO_TASKS: frozenset[str] = frozenset({"pull_new", "follow_next", "retain"})


@dataclass(frozen=True)
class TemplateSpec:
    """一条出片模板（已清洗）：``briefs`` 只含白名单内的非空覆盖，
    ``params`` 只含 ``TEMPLATE_PARAM_KEYS`` 内的非空出片参数，
    ``promo_tasks`` 是套用到项目时推荐的交付形态默认（非 settings 键）。
    ``source`` 区分出厂内置与用户模板；``version`` 随每次改写递增，供方案快照锚定。"""

    id: str
    base: str
    label: str
    desc: str
    briefs: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)
    promo_tasks: tuple[str, ...] = ()
    archived: bool = False
    version: int = 1
    source: str = "user"
    policy: dict[str, str] = field(default_factory=dict)
    quality: dict[str, Any] = field(default_factory=dict)


#: 旧名兼容：现有 API/测试仍可按 ModeTemplate 引用模板规格。
ModeTemplate = TemplateSpec


#: 内置出片模板卡：随代码发布、不可编辑/归档；id 用 ``t_`` 前缀避开用户条目空间，
#: 且 settings 里的同名条目会被 _clean 拒绝（防用户配置覆盖内置卡）。
#: 「先抑后扬情感版」模板卡覆盖：女频先抑后扬品类（调研：越打压越期待反转；
#: 甜宠/情感线放慢节奏转化更高——品类高光逻辑与爽文不同）。
DIALOGUE_FOCUS_SLOW_BURN_BRIEF = (
    "先抑后扬情感：前段连续受压（被轻视/被辜负/被误会）叠加到情绪临界，不删受压过程——"
    "对比需要铺垫，删了铺垫反转就不疼；每段受压都落在一个具体动作或台词上，不喊情绪词；"
    "转折落在动作句上，爽点落地到具体结果；节奏可比爽文慢半拍，把关系与委屈讲透。"
)

BUILTIN_TEMPLATES: dict[str, TemplateSpec] = {
    "t_a0000001": TemplateSpec(
        source="builtin",
        id="t_a0000001",
        base="dialogue_narration",
        label="单冲突高密版",
        desc="前 3 秒强钩子 + 一条主因果线 + 结尾硬悬念",
        briefs={"brief.dialogue_focus": DIALOGUE_FOCUS_DENSE_BRIEF},
    ),
    "t_a0000004": TemplateSpec(
        source="builtin",
        id="t_a0000004",
        base="dialogue_narration",
        label="观点角度",
        desc="先立一句主观点，用原剧证据与可选背景资料撑住它",
        briefs={"brief.dialogue_focus": DIALOGUE_FOCUS_OPINION_BRIEF},
    ),
    "t_a0000005": TemplateSpec(
        source="builtin",
        id="t_a0000005",
        base="dialogue_narration",
        label="盘点角度",
        desc="只盘点本剧的角色、名场面或反转，逐项给证据",
        briefs={"brief.dialogue_focus": DIALOGUE_FOCUS_LIST_BRIEF},
    ),
    "t_a0000006": TemplateSpec(
        source="builtin",
        id="t_a0000006",
        base="dialogue_narration",
        label="先抑后扬情感版",
        desc="连续受压堆到临界再翻盘，情感线放慢半拍讲透",
        briefs={"brief.dialogue_focus": DIALOGUE_FOCUS_SLOW_BURN_BRIEF},
    ),
    "t_a0000002": TemplateSpec(
        source="builtin",
        id="t_a0000002",
        base="raw_clip",
        label="跨集高光混剪",
        desc="一出手就是几集里最炸的名场面，冲突前置、跨集拼贴",
        params={
            "subtitle.burn": "true",
            "subtitle.default_preset": "conflict-impact",
            "export.bgm": "1",
        },
        promo_tasks=("retain",),
    ),
    "t_a0000003": TemplateSpec(
        source="builtin",
        id="t_a0000003",
        base="raw_clip",
        label="金句大字",
        desc="每段一句最扎心台词，大字压屏，人物与情绪一眼可读",
        params={"subtitle.burn": "true", "subtitle.default_preset": "climax"},
        promo_tasks=("retain",),
    ),
}

@dataclass(frozen=True)
class ResolvedTemplate:
    """模板 id 解析后的运行态：模板身份、基础模式、策略与覆盖全部收在一处。

    ``mode`` 保留旧字段名（=模板 id），``template_id`` 属性同值；``base`` 是编排器
    与渲染认的基础模式；``policy`` 是该基础模式的 ModePolicy；``briefs``/``params``/
    ``promo_tasks`` 是模板覆盖。内置模式模板与内置/用户模板卡都走这一形状。
    """

    mode: str
    base: str
    briefs: Mapping[str, str] = field(default_factory=dict)
    params: Mapping[str, str] = field(default_factory=dict)
    promo_tasks: tuple[str, ...] = ()
    policy: mode_vocab.ModePolicy | None = None
    version: int = 1
    source: str = "user"
    label: str = ""
    desc: str = ""
    policy_overrides: Mapping[str, str] = field(default_factory=dict)
    quality: Mapping[str, Any] = field(default_factory=dict)

    @property
    def template_id(self) -> str:
        return self.mode

    def layer(self, settings: dict[str, str]) -> dict[str, str]:
        """规划期用的 settings：brief 覆盖与策略成本参数叠上去；都没有时原样返回同一个对象。"""
        if not self.briefs and not self.policy_overrides:
            return settings
        return {**settings, **self.policy_overrides, **self.briefs}

    def snapshot(self) -> dict[str, Any]:
        """冻结快照：随方案落库，历史方案渲染/审计读它而非当前模板设置。"""
        policy = self.policy
        policy_data: dict[str, Any] | None = None
        if policy is not None:
            policy_data = {
                "name": policy.name,
                "tts": policy.tts,
                "script_driven": policy.script_driven,
                "builder": policy.builder,
                "audit": policy.audit,
                "post_build": policy.post_build,
                "l0": list(policy.l0),
                "l1": list(policy.l1),
                "l1_rules": list(policy.l1_rules),
                "l2": list(policy.l2),
                "costs": dict(policy.costs),
                "episode_intros": policy.episode_intros,
                "order_exempt_promo": list(policy.order_exempt_promo),
                "task_scoped": policy.task_scoped,
            }
        return {
            "template_id": self.mode,
            "base": self.base,
            "version": self.version,
            "source": self.source,
            "label": self.label,
            "desc": self.desc,
            "prompts": dict(self.briefs),
            "params": dict(self.params),
            "promo_tasks": list(self.promo_tasks),
            "policy": policy_data,
            "policy_overrides": dict(self.policy_overrides),
            "quality": dict(self.quality),
        }

    @classmethod
    def from_snapshot(
        cls, data: Mapping[str, Any], *, fallback_id: str = ""
    ) -> ResolvedTemplate | None:
        """从方案里的冻结快照还原运行态；坏快照返回 None 让调用方回退现解析。"""
        base = data.get("base")
        template_id = data.get("template_id") or fallback_id or base
        if not isinstance(base, str) or not base or not isinstance(template_id, str):
            return None
        raw_prompts = data.get("prompts")
        raw_params = data.get("params")
        raw_tasks = data.get("promo_tasks")
        prompts = (
            {str(k): str(v) for k, v in raw_prompts.items()}
            if isinstance(raw_prompts, Mapping)
            else {}
        )
        params = (
            {str(k): str(v) for k, v in raw_params.items()}
            if isinstance(raw_params, Mapping)
            else {}
        )
        tasks = tuple(str(x) for x in raw_tasks) if isinstance(raw_tasks, list) else ()
        raw_overrides = data.get("policy_overrides")
        policy_overrides = (
            {str(k): str(v) for k, v in raw_overrides.items()}
            if isinstance(raw_overrides, Mapping)
            else {}
        )
        raw_quality = data.get("quality")
        quality = dict(raw_quality) if isinstance(raw_quality, Mapping) else {}
        try:
            policy = mode_vocab.policy_of(base)
        except KeyError:
            policy = None
        version_raw = data.get("version")
        version = version_raw if isinstance(version_raw, int) else 1
        return cls(
            mode=template_id,
            base=base,
            briefs=prompts,
            params=params,
            promo_tasks=tasks,
            policy=policy,
            version=max(version, 1),
            source=str(data.get("source") or "user"),
            label=str(data.get("label") or ""),
            desc=str(data.get("desc") or ""),
            policy_overrides=policy_overrides,
            quality=quality,
        )


#: 旧名兼容：ResolvedMode 仍可用。
ResolvedMode = ResolvedTemplate


def builtin_base_templates() -> dict[str, TemplateSpec]:
    """内置 8 个模式的身份模板（id 沿用模式名，顺序跟 mode_vocab 注册序一致）。"""
    from dramaclip.engines.narration import mode_meta

    cards = {card.mode: card for card in mode_meta.default_cards()}
    return {
        mode: TemplateSpec(
            id=mode,
            base=mode,
            label=cards[mode].label,
            desc=cards[mode].desc,
            version=1,
            source="builtin",
        )
        for mode in mode_vocab.SUPPORTED_MODES
        if mode in cards
    }


def builtin_templates() -> dict[str, TemplateSpec]:
    """全部出厂模板：8 张内置身份模板 + 内置模板卡（t_a*）。"""
    return {**builtin_base_templates(), **BUILTIN_TEMPLATES}


def export_payload(template: TemplateSpec) -> dict[str, Any]:
    """模板 → 可导出的 JSON 载荷（与导入共享同一字段形状）。"""
    return {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "template": {
            "id": template.id,
            "base": template.base,
            "label": template.label,
            "desc": template.desc,
            "briefs": dict(template.briefs),
            "params": dict(template.params),
            "promo_tasks": list(template.promo_tasks),
            "version": template.version,
            "source": template.source,
            "policy": dict(template.policy),
            "quality": dict(template.quality),
        },
    }


def parse_templates(settings: dict[str, str]) -> dict[str, TemplateSpec]:
    """读 settings 里的变体表：逐条白名单清洗，坏条目整条丢、不掀整表。

    JSON 坏了回空表；id 不合形状、基础模式不能带变体、名为空、brief 键不在该
    基础模式白名单里的条目都丢——一条手改坏的条目不能让其余变体跟着消失。
    """
    raw = settings.get(SETTINGS_KEY, "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, TemplateSpec] = {}
    for key, fields in data.items():
        template = _clean(str(key), fields)
        if template is not None:
            out[template.id] = template
    return out


def all_templates(settings: dict[str, str]) -> dict[str, TemplateSpec]:
    """全部出片模板：内置 8 张身份模板 → 内置模板卡 → 用户模板（JSON 序）。"""
    return {
        **builtin_base_templates(),
        **BUILTIN_TEMPLATES,
        **parse_templates(settings),
    }


def _clean(key: str, fields: object) -> TemplateSpec | None:
    if not _ID_RE.match(key) or not isinstance(fields, dict) or key in BUILTIN_TEMPLATES:
        return None
    base = fields.get("base")
    label = fields.get("label")
    if base not in TEMPLATE_BASES or not isinstance(label, str) or not label.strip():
        return None
    briefs: dict[str, str] = {}
    raw_briefs = fields.get("briefs")
    allowed = BASE_BRIEF_KEYS.get(str(base), ())
    if isinstance(raw_briefs, dict):
        for brief_key, value in raw_briefs.items():
            if brief_key in allowed and isinstance(value, str) and value.strip():
                briefs[str(brief_key)] = value
    params: dict[str, str] = {}
    raw_params = fields.get("params")
    if isinstance(raw_params, dict):
        for param_key, value in raw_params.items():
            if param_key in TEMPLATE_PARAM_KEYS and isinstance(value, str) and value.strip():
                params[str(param_key)] = value.strip()
    promo_tasks: list[str] = []
    raw_tasks = fields.get("promo_tasks")
    if isinstance(raw_tasks, list):
        for item in raw_tasks:
            task = str(item)
            if task in VALID_PROMO_TASKS and task not in promo_tasks:
                promo_tasks.append(task)
    policy = _clean_policy(fields.get("policy"))
    quality = _clean_quality(fields.get("quality"))
    if not briefs and not params and not promo_tasks and not policy and not quality:
        return None  # 与基础模式毫无差异的条目不是卡，是噪声
    desc = fields.get("desc")
    raw_version = fields.get("version")
    version = (
        raw_version
        if isinstance(raw_version, int) and not isinstance(raw_version, bool) and raw_version > 0
        else 1
    )
    return TemplateSpec(
        id=key,
        base=str(base),
        label=label.strip(),
        desc=desc.strip() if isinstance(desc, str) else "",
        briefs=briefs,
        params=params,
        promo_tasks=tuple(promo_tasks),
        archived=fields.get("archived") is True,
        version=version,
        source="user",
        policy=policy,
        quality=quality,
    )


def resolve(mode: str, settings: dict[str, str]) -> ResolvedTemplate:
    """模板 id → 运行态。内置 8 模板、内置模板卡、用户模板统一解析；未知 id 原样返回
    （受理校验在 api 层先行拦未知；旧 ultra_short_hook 方案行由此原样过下去）。
    """
    template = all_templates(settings).get(mode)
    if template is None:
        try:
            policy = mode_vocab.policy_of(mode)
        except KeyError:
            policy = None
        return ResolvedTemplate(mode=mode, base=mode, policy=policy)
    try:
        policy = mode_vocab.policy_of(template.base)
    except KeyError:
        policy = None
    return ResolvedTemplate(
        mode=mode,
        base=template.base,
        briefs=template.briefs,
        params=template.params,
        promo_tasks=template.promo_tasks,
        policy=policy,
        version=template.version,
        source=template.source,
        label=template.label,
        desc=template.desc,
        policy_overrides=template.policy,
        quality=template.quality,
    )


def resolve_plan(
    plan: Any, settings: dict[str, str], *, fallback_id: str = ""
) -> ResolvedTemplate:
    """方案 → 模板运行态：优先读方案冻结快照，旧方案回退按 id 现解析。

    ``fallback_id`` 通常是方案行的 ``narration_mode``（卡片 id）；旧方案没有
    ``template_id`` 时用它，再退回 ``plan.mode``，保证老库行照常渲染/审计。
    """
    template_id = str(
        getattr(plan, "template_id", "") or fallback_id or getattr(plan, "mode", "")
    )
    snapshot = getattr(plan, "template_policy", None)
    if isinstance(snapshot, Mapping):
        restored = ResolvedTemplate.from_snapshot(snapshot, fallback_id=template_id)
        if restored is not None:
            return restored
    return resolve(template_id, settings)


def base_of(mode: str, settings: dict[str, str]) -> str:
    return resolve(mode, settings).base


def card_ids(settings: dict[str, str]) -> tuple[str, ...]:
    """当前可选的全部模板 id：内置身份模板 + 内置模板卡 + 未归档用户模板（受理校验判据）。"""
    return tuple(v.id for v in all_templates(settings).values() if not v.archived)


def new_id(existing: Iterable[str]) -> str:
    """服务端发号：``t_`` + 8 位十六进制，不取用户输入（id 是身份不是文案）。"""
    taken = set(existing) | set(BUILTIN_TEMPLATES)
    while True:
        candidate = f"t_{uuid.uuid4().hex[:8]}"
        if candidate not in taken:
            return candidate


def brief_defaults(base: str) -> dict[str, str]:
    """某个基础模式的白名单卡与各自的出厂文本（向导里「没改过」显示的就是它）。

    无提示词卡的基础模式（纯原片剪辑）返回空表——它只靠出片参数/交付形态区分。"""
    return {key: llm_prompts.SPEC_BY_KEY[key].default for key in BASE_BRIEF_KEYS.get(base, ())}


#: 传给模板策略参数时永远拒绝的前缀（凭证、路径、端点）。
_FORBIDDEN_POLICY_PREFIXES: tuple[str, ...] = (
    "llm.",
    "cloud.",
    "asr.",
    "tts.",
    "export.",
    "storage.",
    "llama.",
    "audiocpp.",
)
#: 不允许模板关闭的 L0/L1 规则（结构身份与质量门硬规则）。
_L0_L1_GUARDED: frozenset[str] = frozenset(
    {
        "MODE_EMPTY_TIMELINE",
        "MODE_NONPOSITIVE_DURATION",
        "MODE_ORDER_INVERTED",
        "MODE_RAW_NOT_ORIGINAL",
        "MODE_DIALOGUE_EPISODE_SHIFT",
        "MODE_DUAL_SINGLE_VOICE",
        "MODE_DUAL_NO_EVIDENCE",
        "MODE_DUAL_NOT_DUCKED",
        "MODE_LONG_EPISODE_INTERLEAVED",
        "MODE_LONG_EPISODE_SKIPPED",
        "MODE_LONG_INTRO_MISSING",
        "quality_hook_failed",
        "quality_hook_untested",
        "quality_retell_failed",
        "quality_retell_untested",
        "quality_increment_failed",
        "quality_fabrication",
        "quality_ending_failed",
    }
)


def _clean_policy(raw: object) -> dict[str, str]:
    """读时宽松清洗策略覆盖：只留白名单键 + 数值在上下限内。"""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        spec = TEMPLATE_POLICY_KEYS.get(str(key))
        if spec is None:
            continue
        low, high, _kind = spec
        try:
            number = float(str(value).strip())
        except (TypeError, ValueError):
            continue
        if not (low <= number <= high) or number != number:
            continue
        out[str(key)] = str(value).strip()
    return out


def _clean_quality(raw: object) -> dict[str, Any]:
    """读时宽松清洗质量覆盖：hook_min_power 数值夹在 1–9；advisory_off 只收字符串列表。"""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    hook = raw.get("hook_min_power")
    if hook is not None:
        try:
            value = float(str(hook).strip())
        except (TypeError, ValueError):
            value = -1
        if 1.0 <= value <= 9.0:
            out["hook_min_power"] = value
    off = raw.get("advisory_off")
    if isinstance(off, list):
        rules = [str(item) for item in off if str(item).strip()]
        if rules:
            out["advisory_off"] = rules[:20]
    return out


def validate_policy(base: str, policy: object) -> dict[str, str]:
    """写入侧策略覆盖校验：键必须属于该基础模式的成本参数，值必须在上下限内。"""
    if policy is None:
        return {}
    if not isinstance(policy, dict):
        raise ValueError("策略覆盖必须是对象")
    policy_of_base = mode_vocab.policy_of(base)
    allowed = {
        key: TEMPLATE_POLICY_KEYS[key]
        for key in policy_of_base.costs
        if key in TEMPLATE_POLICY_KEYS
    }
    out: dict[str, str] = {}
    for key, value in policy.items():
        if not isinstance(key, str) or key in _FORBIDDEN_POLICY_PREFIXES or (
            "base_url" in key or "api_key" in key or "output_dir" in key
        ):
            raise ValueError(f"这个参数不能进模板策略：{key}")
        spec = allowed.get(key)
        if spec is None:
            raise ValueError(f"这个策略参数不适用于该模式：{key}")
        low, high, kind = spec
        text = str(value).strip()
        if not text:
            continue
        try:
            number = float(text)
        except ValueError as exc:
            raise ValueError(f"策略值必须是数字：{key}={value!r}") from exc
        if kind == "int" and number != int(number):
            raise ValueError(f"策略值必须是整数：{key}={value!r}")
        if not (low <= number <= high):
            raise ValueError(f"策略值超出范围 {low:g}-{high:g}：{key}={value!r}")
        out[key] = str(int(number)) if kind == "int" else str(number)
    return out


def validate_quality(base: str, quality: object) -> dict[str, Any]:
    """写入侧质量覆盖校验：只认 hook_min_power 与 advisory_off；L0/L1 规则不可配置。"""
    if quality is None:
        return {}
    if not isinstance(quality, dict):
        raise ValueError("质量策略必须是对象")
    allowed_l2 = set(mode_vocab.policy_of(base).l2) | {"quality_score_low"}
    out: dict[str, Any] = {}
    for key, value in quality.items():
        if key not in TEMPLATE_QUALITY_KEYS:
            raise ValueError(f"这个质量字段不可被模板覆盖：{key}")
        if key == "hook_min_power":
            try:
                number = float(str(value).strip())
            except (TypeError, ValueError) as exc:
                raise ValueError(f"hook_min_power 必须是数字：{value!r}") from exc
            if not (1.0 <= number <= 9.0):
                raise ValueError(f"hook_min_power 超出范围 1-9：{value!r}")
            out[key] = number
        else:
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                raise ValueError("advisory_off 必须是规则 id 字符串数组")
            rules = [x for x in dict.fromkeys(value) if x.strip()]
            if any(r in _L0_L1_GUARDED for r in rules):
                raise ValueError("L0/L1 规则不可由模板关闭")
            if any(r not in allowed_l2 for r in rules):
                raise ValueError(
                    f"advisory_off 只能关闭该模式登记的 L2 劝告规则：{sorted(allowed_l2)}"
                )
            if rules:
                out[key] = rules[:20]
    return out


def validate_template_fields(
    base: str,
    *,
    briefs: object = None,
    params: object = None,
    promo_tasks: object = None,
    policy: object = None,
    quality: object = None,
) -> tuple[dict[str, str], dict[str, str], tuple[str, ...], dict[str, str], dict[str, Any]]:
    """模板全部可编辑字段的统一校验入口（create/update/import/dry-run 共用）。"""
    return (
        validate_briefs(base, briefs),
        validate_params(params),
        validate_promo_tasks(promo_tasks),
        validate_policy(base, policy),
        validate_quality(base, quality),
    )


def validate_briefs(base: str, briefs: object) -> dict[str, str]:
    """写入侧 brief 校验：允许整段为空（差异可全在出片参数）；给了就必须落在该基础
    模式真的会读的那几张卡上。抛 ValueError（api 层转域错误）：静默丢弃会让用户以为改了。"""
    if briefs is None:
        return {}
    if not isinstance(briefs, dict):
        raise ValueError("槽位覆盖必须是对象")
    allowed = BASE_BRIEF_KEYS.get(base, ())
    if not allowed:
        if any(str(key).strip() for key in briefs):
            raise ValueError("这个模式没有可覆盖的提示词卡（只能配出片参数）")
        return {}
    out: dict[str, str] = {}
    for key, value in briefs.items():
        if key not in allowed:
            raise ValueError(f"这个模式不读这张卡：{key}（改了也不会生效）")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"槽位覆盖不能为空：{key}")
        if len(value) > llm_prompts.MAX_PROMPT_CHARS:
            raise ValueError(f"槽位覆盖超出上限（{llm_prompts.MAX_PROMPT_CHARS} 字）：{key}")
        out[str(key)] = value
    return out


def validate_params(params: object) -> dict[str, str]:
    """写入侧出片参数校验：键必须在 ``TEMPLATE_PARAM_KEYS`` 白名单内，值非空、限长。

    白名单是安全边界——密钥、绝对路径、端点地址根本不在表里，等于把「模板能带什么」
    钉成一份可审计的清单，而不是把整张 settings 敞口给模板。方案数 K 单独校验为数字。
    """
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise ValueError("出片参数必须是对象")
    out: dict[str, str] = {}
    for key, value in params.items():
        if key not in TEMPLATE_PARAM_KEYS:
            raise ValueError(f"这个参数不能进出片预设：{key}")
        text = str(value).strip()
        if not text:
            continue
        if key == "narration.variants_per_mode" and not text.isdigit():
            raise ValueError("方案数 K 必须是数字")
        if len(text) > MAX_PARAM_VALUE_CHARS:
            raise ValueError(f"参数值超出上限（{MAX_PARAM_VALUE_CHARS} 字）：{key}")
        out[str(key)] = text
    return out


def validate_promo_tasks(promo_tasks: object) -> tuple[str, ...]:
    """交付形态默认：只收 VALID_PROMO_TASKS 内的值，去重保序；给错值抛 ValueError。"""
    if promo_tasks is None:
        return ()
    if not isinstance(promo_tasks, list):
        raise ValueError("交付形态必须是数组")
    out: list[str] = []
    for item in promo_tasks:
        task = str(item)
        if task not in VALID_PROMO_TASKS:
            raise ValueError(f"未知交付形态：{item}")
        if task not in out:
            out.append(task)
    return tuple(out)


def _require_differs(
    briefs: dict[str, str],
    params: dict[str, str],
    promo_tasks: tuple[str, ...] = (),
    *,
    policy: dict[str, str] | None = None,
    quality: dict[str, Any] | None = None,
) -> None:
    """一张新卡必须至少有一项（提示词/出片参数/交付形态/策略/质量）区别于基础模式。"""
    if not briefs and not params and not promo_tasks and not policy and not quality:
        raise ValueError(
            "至少要改一条提示词、出片参数、交付形态、策略或质量设置，否则它与基础模式没有区别"
        )


def create(
    templates: Mapping[str, TemplateSpec],
    *,
    base: str,
    label: str,
    desc: str = "",
    briefs: object = None,
    params: object = None,
    promo_tasks: object = None,
    policy: object = None,
    quality: object = None,
    template_id: str | None = None,
    version: int = 1,
) -> tuple[dict[str, TemplateSpec], TemplateSpec]:
    """造一张出片模板，返回 (新表, 新条目)（入参不动）。"""
    if base not in TEMPLATE_BASES:
        raise ValueError(f"这个模式不能带预设：{base}")
    active = sum(1 for v in templates.values() if not v.archived)
    if active >= MAX_ACTIVE:
        raise ValueError(f"预设最多 {MAX_ACTIVE} 条，请先归档不用的")
    clean_briefs, clean_params, clean_tasks, clean_policy, clean_quality = (
        validate_template_fields(
            base,
            briefs=briefs,
            params=params,
            promo_tasks=promo_tasks,
            policy=policy,
            quality=quality,
        )
    )
    _require_differs(
        clean_briefs,
        clean_params,
        clean_tasks,
        policy=clean_policy,
        quality=clean_quality,
    )
    if template_id is not None:
        if not _ID_RE.match(template_id):
            raise ValueError(f"模板 id 形状不合法：{template_id}")
        if template_id in BUILTIN_TEMPLATES or template_id in templates:
            raise ValueError(f"模板 id 已存在：{template_id}")
        new_template_id = template_id
    else:
        new_template_id = new_id(templates)
    template = TemplateSpec(
        id=new_template_id,
        base=base,
        label=label,
        desc=desc,
        briefs=clean_briefs,
        params=clean_params,
        promo_tasks=clean_tasks,
        policy=clean_policy,
        quality=clean_quality,
        version=version if isinstance(version, int) and version > 0 else 1,
    )
    return {**templates, template.id: template}, template


def duplicate(
    templates: Mapping[str, TemplateSpec],
    source_mode: str,
    *,
    label: str,
    desc: str | None = None,
) -> tuple[dict[str, TemplateSpec], TemplateSpec]:
    """复制一张模板（内置模板卡或用户模板）为新用户模板；来源必须是已有覆盖的卡。"""
    sources = builtin_templates()
    sources.update(templates)
    source = sources.get(source_mode)
    if source is None:
        raise ValueError(f"未知模板：{source_mode}")
    if not source.briefs and not source.params and not source.promo_tasks:
        raise ValueError("这是内置基础模板（没有可复制的覆盖）；请从它新建并至少改一项")
    return create(
        templates,
        base=source.base,
        label=label,
        desc=source.desc if desc is None else desc,
        briefs=dict(source.briefs),
        params=dict(source.params),
        promo_tasks=list(source.promo_tasks),
        policy=dict(source.policy),
        quality=dict(source.quality),
    )


def update(
    templates: Mapping[str, TemplateSpec],
    mode: str,
    *,
    label: str | None = None,
    desc: str | None = None,
    briefs: object = None,
    params: object = None,
    promo_tasks: object = None,
    policy: object = None,
    quality: object = None,
) -> dict[str, TemplateSpec]:
    """改名/副标题/提示词/参数/交付形态/策略/质量覆盖；缺省字段不动。返回新表（入参不动）。"""
    current = _require(templates, mode)
    clean_briefs = validate_briefs(current.base, briefs) if briefs is not None else current.briefs
    clean_params = validate_params(params) if params is not None else current.params
    clean_tasks = (
        validate_promo_tasks(promo_tasks) if promo_tasks is not None else current.promo_tasks
    )
    clean_policy = validate_policy(current.base, policy) if policy is not None else current.policy
    clean_quality = (
        validate_quality(current.base, quality) if quality is not None else current.quality
    )
    _require_differs(
        clean_briefs,
        clean_params,
        clean_tasks,
        policy=clean_policy,
        quality=clean_quality,
    )
    return {
        **templates,
        mode: replace(
            current,
            label=label if label is not None else current.label,
            desc=desc if desc is not None else current.desc,
            briefs=clean_briefs,
            params=clean_params,
            promo_tasks=clean_tasks,
            policy=clean_policy,
            quality=clean_quality,
            version=current.version + 1,
        ),
    }


def set_archived(
    templates: Mapping[str, TemplateSpec], mode: str, archived: object
) -> dict[str, TemplateSpec]:
    """归档/恢复：软下架，条目与历史方案都不删。恢复受在用上限约束。"""
    current = _require(templates, mode)
    flag = archived is True
    if not flag:
        active = sum(1 for v in templates.values() if not v.archived and v.id != mode)
        if active >= MAX_ACTIVE:
            raise ValueError(f"变体最多 {MAX_ACTIVE} 条，请先归档不用的")
    return {**templates, mode: replace(current, archived=flag)}


def _require(templates: Mapping[str, TemplateSpec], mode: str) -> TemplateSpec:
    template = templates.get(mode)
    if template is None:
        raise ValueError(f"未知预设：{mode}")
    return template


def validate_template_payload(fields: object) -> dict[str, Any]:
    """干跑/导入/新建共用的字段校验：返回清洗后字段，不写库；不合法抛 ValueError。"""
    if not isinstance(fields, dict):
        raise ValueError("模板内容必须是对象")
    base = fields.get("base")
    if base not in TEMPLATE_BASES:
        raise ValueError(f"这个模式不能带预设：{base}")
    label, desc = validate_label_desc(fields)
    clean_briefs, clean_params, clean_tasks, clean_policy, clean_quality = (
        validate_template_fields(
            str(base),
            briefs=fields.get("briefs"),
            params=fields.get("params"),
            promo_tasks=fields.get("promo_tasks"),
            policy=fields.get("policy"),
            quality=fields.get("quality"),
        )
    )
    _require_differs(
        clean_briefs,
        clean_params,
        clean_tasks,
        policy=clean_policy,
        quality=clean_quality,
    )
    return {
        "base": str(base),
        "label": label,
        "desc": desc,
        "briefs": clean_briefs,
        "params": clean_params,
        "promo_tasks": list(clean_tasks),
        "policy": clean_policy,
        "quality": clean_quality,
    }


def validate_label_desc(fields: Mapping[str, Any]) -> tuple[str, str]:
    """名称/副标题的写入校验（新建、导入、干跑共用口径）与上限常量同源。"""
    raw_label = fields.get("label")
    label = str(raw_label).strip() if raw_label is not None else ""
    if not label:
        raise ValueError("模板名不能为空")
    if len(label) > mode_vocab.LABEL_MAX_CHARS:
        raise ValueError(f"模板名超出上限（{mode_vocab.LABEL_MAX_CHARS} 字）")
    desc = str(fields.get("desc") or "").strip()
    if len(desc) > mode_vocab.DESC_MAX_CHARS:
        raise ValueError(f"副标题超出上限（{mode_vocab.DESC_MAX_CHARS} 字）")
    return label, desc


def dry_run(
    templates: Mapping[str, TemplateSpec],
    fields: object,
    *,
    existing_id: str | None = None,
) -> dict[str, Any]:
    """保存前干跑校验：返回清洗后的可保存字段、结构化问题与差异摘要（不写库、不发号）。"""
    problems: list[str] = []
    cleaned: dict[str, Any] | None = None
    try:
        cleaned = validate_template_payload(fields)
    except ValueError as exc:
        problems.append(str(exc))
    template = cleaned
    if template is not None:
        label_conflict = next(
            (
                v.id
                for v in templates.values()
                if v.label == template["label"] and v.id != (existing_id or template.get("id"))
            ),
            None,
        )
        if label_conflict is not None:
            problems.append(f"已有同名卡片：{template['label']}")
        active = sum(1 for v in templates.values() if not v.archived and v.id != existing_id)
        if active >= MAX_ACTIVE:
            problems.append(f"预设最多 {MAX_ACTIVE} 条，请先归档不用的")
    diff = template_diff(fields, cleaned) if cleaned is not None else {}
    return {
        "ok": not problems,
        "problems": problems,
        "template": cleaned,
        "diff": diff,
    }


def template_diff(raw: object, cleaned: Mapping[str, Any] | None) -> dict[str, Any]:
    """干跑差异摘要：粗查输入与清洗结果不一致的地方（被丢弃/被改写）。"""
    if not isinstance(raw, Mapping) or cleaned is None:
        return {}
    dropped: list[str] = []
    for section in ("briefs", "params", "policy"):
        given = raw.get(section)
        kept = cleaned.get(section) or {}
        if isinstance(given, Mapping):
            dropped.extend(
                f"{section}.{key}"
                for key, value in given.items()
                if str(value).strip() and key not in kept
            )
    return {"dropped": dropped}


def dump(templates: Mapping[str, TemplateSpec]) -> str:
    """模板表 → settings 里的 JSON 串（形状与 ``_clean`` 读的那面是同一份，改要两边改）。

    params 为空时不写这个键——旧数据（无 params）读作空覆盖，往返稳定，无需迁移。"""
    return json.dumps(
        {
            v.id: _dump_entry(v)
            for v in templates.values()
        },
        ensure_ascii=False,
    )


def _dump_entry(v: TemplateSpec) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "base": v.base,
        "label": v.label,
        "desc": v.desc,
        "briefs": v.briefs,
        "archived": v.archived,
        "version": v.version,
    }
    if v.params:
        entry["params"] = v.params
    if v.promo_tasks:
        entry["promo_tasks"] = list(v.promo_tasks)
    if v.policy:
        entry["policy"] = v.policy
    if v.quality:
        entry["quality"] = v.quality
    return entry
