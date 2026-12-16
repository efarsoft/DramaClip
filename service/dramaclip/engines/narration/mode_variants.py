"""模式变体：内置编排器 + 槽位 brief 覆盖 = 一张新卡（0.2.9 C 批模式配置化）。

变体不改时间轴行为——它复用基础模式的编排器，只换「这张卡叫什么」与「每个槽
写什么」。brief 覆盖走 B 批的提示词登记表键，规划期叠在 settings 上
（ResolvedMode.layer）；所以出片链路里按模式分流的地方看到的仍是基础模式
（PlanData.mode、自检表、渲染、导出审计全不认变体），只有用户看到的卡片身份是
变体 id（方案行的 narration_mode、任务轴、进度行、token 归账）。

能带变体的基础模式 = mode_vocab.SLOT_FILLED_MODES（七个逐槽填词的模式），且变体
必须至少覆盖一条 brief——否则它就是基础模式的复制品，不是新卡。

数据住 settings 的 ``modes.variants_json``（与 ``modes.meta_json`` 同纪律：默认在
代码、库里只存用户造的东西）。归档是软下架：卡不再可选，历史方案照常按名渲染。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_vocab

SETTINGS_KEY = "modes.variants_json"
MAX_ACTIVE = 20
_ID_RE = re.compile(r"^v_[0-9a-f]{8}$")

#: 能带变体的基础模式：会逐槽填词的七个（要配音、且不是剧本驱动）。
VARIANT_BASES: frozenset[str] = frozenset(mode_vocab.SLOT_FILLED_MODES)

#: 每个基础模式「真的会读」的 brief 卡 = 变体可覆盖的白名单。声明式，由
#: test_mode_variants 用覆盖差分实测钉住：改其中一个键，必须让该模式至少一条
#: 槽位变；不在表里的键对那个模式是死覆盖（改了不生效的假控件）。
BASE_BRIEF_KEYS: dict[str, tuple[str, ...]] = {
    "intro_narration": ("brief.intro_hook", "brief.cta_intro"),
    "cross_narration": (
        "brief.cross_bridge",
        "brief.cta_cross",
        "brief.role_identity",
        "brief.role_pressure",
        "brief.role_twist",
        "brief.role_consequence",
        "brief.role_cliffhanger",
    ),
    "ultra_short_hook": ("brief.hook_ultra", "brief.cta_ultra"),
    "full_narration": (
        "brief.role_identity",
        "brief.role_pressure",
        "brief.role_deal",
        "brief.role_twist",
        "brief.role_consequence",
        "brief.role_advance",
        "brief.role_cliffhanger",
        "brief.cta_full",
    ),
    "dual_host_chat": (
        "brief.dual_open",
        "brief.dual_respond",
        "brief.dual_probe",
        "brief.cta_dual",
    ),
    "inner_monologue": (
        "brief.mono_open",
        "brief.mono_climax",
        "brief.mono_push",
        "brief.cta_mono",
    ),
    "long_story": ("brief.long_intro_first", "brief.long_intro_next"),
}


@dataclass(frozen=True)
class ModeVariant:
    """一条变体（已清洗）：``briefs`` 只含白名单内的非空覆盖。"""

    id: str
    base: str
    label: str
    desc: str
    briefs: dict[str, str] = field(default_factory=dict)
    archived: bool = False


@dataclass(frozen=True)
class ResolvedMode:
    """一张卡归到引擎身份后的结果：``mode`` 是卡片 id，``base`` 是编排器认的身份。"""

    mode: str
    base: str
    briefs: Mapping[str, str] = field(default_factory=dict)

    def layer(self, settings: dict[str, str]) -> dict[str, str]:
        """规划期用的 settings：变体把 brief 覆盖叠上去；内置原样返回同一个对象
        （内置路径连对象身份都不变，出厂行为逐字节不动的把握在这）。"""
        return {**settings, **self.briefs} if self.briefs else settings


def parse_variants(settings: dict[str, str]) -> dict[str, ModeVariant]:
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
    out: dict[str, ModeVariant] = {}
    for key, fields in data.items():
        variant = _clean(str(key), fields)
        if variant is not None:
            out[variant.id] = variant
    return out


def _clean(key: str, fields: object) -> ModeVariant | None:
    if not _ID_RE.match(key) or not isinstance(fields, dict):
        return None
    base = fields.get("base")
    label = fields.get("label")
    if base not in VARIANT_BASES or not isinstance(label, str) or not label.strip():
        return None
    briefs: dict[str, str] = {}
    raw_briefs = fields.get("briefs")
    allowed = BASE_BRIEF_KEYS[str(base)]
    if isinstance(raw_briefs, dict):
        for brief_key, value in raw_briefs.items():
            if brief_key in allowed and isinstance(value, str) and value.strip():
                briefs[str(brief_key)] = value
    desc = fields.get("desc")
    return ModeVariant(
        id=key,
        base=str(base),
        label=label.strip(),
        desc=desc.strip() if isinstance(desc, str) else "",
        briefs=briefs,
        archived=fields.get("archived") is True,
    )


def resolve(mode: str, settings: dict[str, str]) -> ResolvedMode:
    """卡片 id → 引擎身份。内置与未知 id 原样返回（受理校验在 api 层先行拦未知）。"""
    variant = parse_variants(settings).get(mode)
    if variant is None:
        return ResolvedMode(mode=mode, base=mode)
    return ResolvedMode(mode=mode, base=variant.base, briefs=variant.briefs)


def base_of(mode: str, settings: dict[str, str]) -> str:
    return resolve(mode, settings).base


def card_ids(settings: dict[str, str]) -> tuple[str, ...]:
    """当前可选的全部卡片 id：内置九张 + 未归档的变体（受理校验的判据）。"""
    active = tuple(v.id for v in parse_variants(settings).values() if not v.archived)
    return (*mode_vocab.SUPPORTED_MODES, *active)


def new_id(existing: Iterable[str]) -> str:
    """服务端发号：``v_`` + 8 位十六进制，不取用户输入（id 是身份不是文案）。"""
    taken = set(existing)
    while True:
        candidate = f"v_{uuid.uuid4().hex[:8]}"
        if candidate not in taken:
            return candidate


def brief_defaults(base: str) -> dict[str, str]:
    """某个基础模式的白名单卡与各自的出厂文本（向导里「没改过」显示的就是它）。"""
    return {key: llm_prompts.SPEC_BY_KEY[key].default for key in BASE_BRIEF_KEYS[base]}


def validate_briefs(base: str, briefs: object) -> dict[str, str]:
    """写入侧校验：必须是 {键: 文本}，键在该基础模式白名单内，文本非空、至少一条。

    抛 ValueError（api 层转成域错误）：静默丢弃会让用户以为改了、其实没存。
    """
    if briefs is None:
        briefs = {}
    if not isinstance(briefs, dict):
        raise ValueError("槽位覆盖必须是对象")
    allowed = BASE_BRIEF_KEYS[base]
    out: dict[str, str] = {}
    for key, value in briefs.items():
        if key not in allowed:
            raise ValueError(f"这个模式不读这张卡：{key}（改了也不会生效）")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"槽位覆盖不能为空：{key}")
        if len(value) > llm_prompts.MAX_PROMPT_CHARS:
            raise ValueError(f"槽位覆盖超出上限（{llm_prompts.MAX_PROMPT_CHARS} 字）：{key}")
        out[str(key)] = value
    if not out:
        raise ValueError("变体至少要改一条槽位文案，否则它与基础模式没有区别")
    return out


def create(
    variants: Mapping[str, ModeVariant],
    *,
    base: str,
    label: str,
    desc: str = "",
    briefs: object = None,
) -> tuple[dict[str, ModeVariant], ModeVariant]:
    """造一条变体，返回 (新表, 新变体)（入参不动）。"""
    if base not in VARIANT_BASES:
        raise ValueError(f"这个模式不能带变体：{base}")
    active = sum(1 for v in variants.values() if not v.archived)
    if active >= MAX_ACTIVE:
        raise ValueError(f"变体最多 {MAX_ACTIVE} 条，请先归档不用的")
    variant = ModeVariant(
        id=new_id(variants),
        base=base,
        label=label,
        desc=desc,
        briefs=validate_briefs(base, briefs),
    )
    return {**variants, variant.id: variant}, variant


def update(
    variants: Mapping[str, ModeVariant],
    mode: str,
    *,
    label: str | None = None,
    desc: str | None = None,
    briefs: object = None,
) -> dict[str, ModeVariant]:
    """改名/副标题/槽位覆盖；缺省字段不动。返回新表（入参不动）。"""
    current = _require(variants, mode)
    clean_briefs = validate_briefs(current.base, briefs) if briefs is not None else None
    updated = replace(
        current,
        label=label if label is not None else current.label,
        desc=desc if desc is not None else current.desc,
        briefs=clean_briefs if clean_briefs is not None else current.briefs,
    )
    return {**variants, mode: updated}


def set_archived(
    variants: Mapping[str, ModeVariant], mode: str, archived: object
) -> dict[str, ModeVariant]:
    """归档/恢复：软下架，条目与历史方案都不删。恢复受在用上限约束。"""
    current = _require(variants, mode)
    flag = archived is True
    if not flag:
        active = sum(1 for v in variants.values() if not v.archived and v.id != mode)
        if active >= MAX_ACTIVE:
            raise ValueError(f"变体最多 {MAX_ACTIVE} 条，请先归档不用的")
    return {**variants, mode: replace(current, archived=flag)}


def _require(variants: Mapping[str, ModeVariant], mode: str) -> ModeVariant:
    variant = variants.get(mode)
    if variant is None:
        raise ValueError(f"未知变体：{mode}")
    return variant


def dump(variants: Mapping[str, ModeVariant]) -> str:
    """变体表 → settings 里的 JSON 串（形状与 ``_clean`` 读的那面是同一份，改要两边改）。"""
    return json.dumps(
        {
            v.id: {
                "base": v.base,
                "label": v.label,
                "desc": v.desc,
                "briefs": v.briefs,
                "archived": v.archived,
            }
            for v in variants.values()
        },
        ensure_ascii=False,
    )
