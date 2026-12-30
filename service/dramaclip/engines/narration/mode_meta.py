"""模式卡元数据：内置八卡的默认展示表 + settings 覆盖的合并视图。

A 批（模式配置化）：label/desc 可改、可隐藏、可排序。默认值只有这里一份——
``pipeline.MODE_LABELS`` 引用本表的标签（进 prompt 与日志的那个名字跟用户改的
名走，口径才一致）；覆盖存 settings 的 ``modes.meta_json``，库里只存真正改过
的卡（与 llm_prompts「默认在代码、settings 只存覆盖」同一纪律）。

needs / task_scoped 不开放配置：两者都从 `mode_vocab` 派生（tts 位与零文案
集合），露成配置等于给「含 AI 配音」这枚徽章发撒谎权。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from dramaclip.engines.narration import mode_templates, mode_vocab

SETTINGS_KEY = "modes.meta_json"
LABEL_MAX_CHARS = mode_vocab.LABEL_MAX_CHARS
DESC_MAX_CHARS = mode_vocab.DESC_MAX_CHARS

# 内置默认表：label 沿用 2026-12-07 两轮裁决的旧名（业主用惯的名一个不改），
# desc 是同日裁决的「它替用户解决什么」副标题。排列顺序 = 前端网格的现行默认序
# （长剧情第六格、双人对谈/内心独白收尾）——它 ≠ mode_vocab 的注册序（长剧情
# 2026-12-07 补位注册在最后），推荐/方案卡的序仍跟注册序走，两边各管各的语义。
_DEFAULTS: tuple[dict[str, str], ...] = (
    {
        "mode": "raw_clip",
        "label": "纯原片剪辑",
        "desc": "不写文案、不配音，几分钟出一条，用来铺量测品",
    },
    {
        "mode": "intro_narration",
        "label": "片头解说",
        "desc": "前 3 秒决定划不划走，把最炸的放开头",
    },
    {
        "mode": "cross_narration",
        "label": "交叉解说",
        "desc": "纯解说闷、纯原声看不懂，交替能兼顾",
    },
    {
        "mode": "dialogue_narration",
        "label": "剧情解说",
        "desc": "讲清一段完整冲突，结局留钩，完播高",
    },
    {
        "mode": "full_narration",
        "label": "全片解说",
        "desc": "一部剧一条高密解说，关键结局留原剧",
    },
    {
        "mode": "long_story",
        "label": "长剧情",
        "desc": "连着放三集，看到一半就想追全集",
    },
    {
        "mode": "dual_host_chat",
        "label": "双人对谈",
        "desc": "像两个真人在推荐，适合做人格号",
    },
    {
        "mode": "inner_monologue",
        "label": "内心独白",
        "desc": "代入感最强，观众容易「我就是他」",
    },
)

#: 进 prompt 与日志的标签默认表（pipeline.MODE_LABELS 引用它，第二处真相不设）。
DEFAULT_LABELS: dict[str, str] = {entry["mode"]: entry["label"] for entry in _DEFAULTS}

#: needs 派生：有 TTS 位=要文案也要配音；零文案模式（当前仅纯原片剪辑）两者皆无。
_NEEDS_BY_TTS: dict[bool, tuple[str, ...]] = {True: ("copy", "voice"), False: ()}


@dataclass(frozen=True)
class ModeCard:
    """单张模式卡的合并视图（默认值 + 覆盖已套用）。"""

    mode: str
    label: str
    desc: str
    needs: tuple[str, ...]
    task_scoped: bool
    hidden: bool
    order: int
    overridden: bool
    #: 内置预设绑定的出片参数覆盖（可编辑、可恢复出厂）；未设为空表。与自定义模板对称。
    params: dict[str, str] = field(default_factory=dict)
    #: 内置预设的交付形态默认（生成 seed 用）；空=不预设。与自定义模板对称。
    promo_tasks: tuple[str, ...] = ()
    #: 变体卡的基础模式；内置卡为 None。needs/task_scoped/排序都继承它。
    template_of: str | None = None
    #: 模板来源：builtin=出厂内置（含内置模板卡），user=用户造/导入的模板。
    source: str = "builtin"


def default_cards() -> tuple[ModeCard, ...]:
    """内置八卡的默认视图（无覆盖）：网格序 = _DEFAULTS 排列序。"""
    return tuple(
        ModeCard(
            mode=entry["mode"],
            label=entry["label"],
            desc=entry["desc"],
            needs=_NEEDS_BY_TTS[mode_vocab.spec_of(entry["mode"]).tts],
            task_scoped=mode_vocab.task_scoped(entry["mode"]),
            hidden=False,
            order=index,
            overridden=False,
        )
        for index, entry in enumerate(_DEFAULTS)
    )


def parse_overrides(settings: dict[str, str]) -> dict[str, dict[str, object]]:
    """读 settings 里的覆盖块：字段级白名单清洗，坏值丢弃不整卡拒绝。

    JSON 坏了回空表——内置卡不能因为一条手改坏的 JSON 全灭；未知模式与未知
    字段同罪丢弃（内置卡下线是代码裁决的事，不是配置能干的事）。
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
    known = {entry["mode"] for entry in _DEFAULTS}
    out: dict[str, dict[str, object]] = {}
    for mode, fields in data.items():
        if mode not in known or not isinstance(fields, dict):
            continue
        clean = _clean_fields(fields)
        if clean:
            out[str(mode)] = clean
    return out


def _clean_fields(fields: dict[str, object]) -> dict[str, object]:
    clean: dict[str, object] = {}
    for key, value in fields.items():
        if key == "label":
            if isinstance(value, str) and value.strip():
                clean[key] = value.strip()
        elif key == "desc":
            if isinstance(value, str) and len(value.strip()) <= DESC_MAX_CHARS:
                clean[key] = value.strip()
        elif key == "hidden":
            if isinstance(value, bool) and value:
                clean[key] = value
        elif key == "order" and (
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
        ):
            clean[key] = value
        elif key == "params" and isinstance(value, dict):
            # 读时宽松保留（键值都强转字符串）；白名单与引用存在性在写入侧 api 校验。
            kept = {
                str(k): str(v)
                for k, v in value.items()
                if isinstance(v, (str, int, float, bool))
            }
            if kept:
                clean[key] = kept
        elif key == "promo_tasks" and isinstance(value, list):
            kept_tasks = list(
                dict.fromkeys(str(x) for x in value if str(x) in mode_templates.VALID_PROMO_TASKS)
            )
            if kept_tasks:
                clean[key] = kept_tasks
    return clean


def merged_cards(settings: dict[str, str]) -> list[ModeCard]:
    """默认视图套上覆盖：order 生效排序（未覆盖的卡按默认序稳定垫底同位次）。

    变体卡（C 批）跟在各自基础卡后面、按造的先后排：基础卡被拖到哪、它的变体
    跟到哪；基础卡被隐藏，变体一并藏（用户说的是「这个模式我不用」）。已归档的
    变体留在视图里但不可选——历史方案还要靠它把 id 渲染成名字。
    """
    overrides = parse_overrides(settings)
    builtin = sorted(
        _builtin_cards(overrides), key=lambda card: (card.order, default_order_of(card.mode))
    )
    # 出片模板卡：内置卡在前、用户卡在后（all_templates 已按此序），都挂到各自基础卡后。
    by_base: dict[str, list[mode_templates.TemplateSpec]] = {}
    for template in mode_templates.all_templates(settings).values():
        if template.id == template.base:
            continue
        by_base.setdefault(template.base, []).append(template)
    cards: list[ModeCard] = []
    for card in builtin:
        cards.append(card)
        for template in by_base.get(card.mode, ()):
            cards.append(
                ModeCard(
                    mode=template.id,
                    label=template.label,
                    desc=template.desc,
                    needs=card.needs,
                    task_scoped=card.task_scoped,
                    hidden=card.hidden or template.archived,
                    order=card.order,
                    overridden=True,
                    params=dict(template.params),
                    promo_tasks=tuple(template.promo_tasks),
                    template_of=template.base,
                    source=template.source,
                )
            )
    return cards


def _builtin_cards(overrides: dict[str, dict[str, object]]) -> list[ModeCard]:
    cards: list[ModeCard] = []
    for index, entry in enumerate(_DEFAULTS):
        fields = overrides.get(entry["mode"], {})
        raw_label = fields.get("label")
        raw_desc = fields.get("desc")
        raw_order = fields.get("order")
        if isinstance(raw_order, int) and not isinstance(raw_order, bool):
            order_value: int = int(raw_order)
        else:
            order_value = index
        raw_params = fields.get("params")
        params_value = (
            {str(k): str(v) for k, v in raw_params.items()} if isinstance(raw_params, dict) else {}
        )
        raw_tasks = fields.get("promo_tasks")
        promo_value = tuple(str(x) for x in raw_tasks) if isinstance(raw_tasks, list) else ()
        cards.append(
            ModeCard(
                mode=entry["mode"],
                label=str(raw_label) if isinstance(raw_label, str) else entry["label"],
                desc=str(raw_desc) if isinstance(raw_desc, str) else entry["desc"],
                needs=_NEEDS_BY_TTS[mode_vocab.spec_of(entry["mode"]).tts],
                task_scoped=mode_vocab.task_scoped(entry["mode"]),
                hidden=bool(fields.get("hidden", False)),
                order=order_value,
                overridden=bool(fields),
                params=params_value,
                promo_tasks=promo_value,
            )
        )
    return cards


def default_order_of(mode: str) -> int:
    for index, entry in enumerate(_DEFAULTS):
        if entry["mode"] == mode:
            return index
    raise KeyError(f"未知模式：{mode}")


def apply_override(
    overrides: dict[str, dict[str, object]],
    mode: str,
    fields: dict[str, object],
) -> dict[str, dict[str, object]]:
    """单卡覆盖合并写入，返回新表（入参不动）。

    与默认同值的字段不落库（prompts.save 的「一字不差=没覆盖」同款纪律）；
    全部字段都被削平后整卡键删除——库里永远只躺真正改过的东西。
    """
    defaults = {entry["mode"]: entry for entry in _DEFAULTS}
    if mode not in defaults:
        raise KeyError(f"未知模式：{mode}")
    merged = dict(overrides.get(mode, {}))
    for key, value in fields.items():
        if key in ("label", "desc") and value == defaults[mode].get(key):
            merged.pop(key, None)
        elif key == "hidden" and value is False:
            merged.pop(key, None)  # False 就是默认态，不存
        elif key == "order" and value == default_order_of(mode):
            merged.pop(key, None)
        elif key == "params" and not value:
            merged.pop("params", None)  # 空参数包=默认态，不落库
        elif key == "promo_tasks" and not value:
            merged.pop("promo_tasks", None)  # 空形态默认=不预设，不落库
        else:
            merged[key] = value
    if merged:
        return {**{k: v for k, v in overrides.items() if k != mode}, mode: merged}
    return {k: v for k, v in overrides.items() if k != mode}


def clear_override(
    overrides: dict[str, dict[str, object]], mode: str
) -> dict[str, dict[str, object]]:
    """恢复单卡默认：删覆盖键即可，默认值永远在代码里。"""
    return {k: v for k, v in overrides.items() if k != mode}


def merged_labels(settings: dict[str, str]) -> dict[str, str]:
    """进 prompt 与日志的标签合并视图：用户改了名，prompt 与日志跟着改。

    pipeline.MODE_LABELS（默认值）的调用方要的是「显示给用户看的那个名字」——
    推荐菜单、文案提示词、进度播报都从这里取，不各自再读默认表。
    """
    return {card.mode: card.label for card in merged_cards(settings)}
