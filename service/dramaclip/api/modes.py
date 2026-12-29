"""modes 命名空间：模式卡元数据的查看与覆盖 + 变体的建/改/归档（0.2.9 A/C 批）。

默认值在 mode_meta，settings 的 ``modes.meta_json`` 只存真正改过的卡；写后同步
回填运行时快照 ``context.settings``——渲染层与出片链路读的都是它（prompts 命名
空间同一纪律）。needs/task_scoped 是派生值不收写入：那是 mode_vocab 的能力位，
不是卡片文案。

变体（C 批）住 ``modes.templates_json``：内置编排器 + 槽位 brief 覆盖。变体的
名字/副标题只走 ``modes.template.update`` 一个写口（``modes.meta.update`` 只认内置
卡）——同一个字段两个写口，迟早改出两份真相。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_meta, mode_templates
from dramaclip.engines.narration import styles as narration_styles
from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES, policy_of, spec_of
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.subtitle import presets as subtitle_presets
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcDomainError

#: 本命名空间错误码：与本目录其他模块各自声明的既有做法一致。
_ERROR_UNKNOWN_MODE = -33001
_ERROR_INVALID_FIELD = -33002


def _list_modes(context: AppContext) -> dict[str, Any]:
    templates = mode_templates.parse_templates(context.settings)
    return {
        "schema_version": mode_templates.EXPORT_SCHEMA_VERSION,
        "modes": [
            {
                "mode": card.mode,
                "label": card.label,
                "desc": card.desc,
                "needs": list(card.needs),
                "task_scoped": card.task_scoped,
                "hidden": card.hidden,
                "order": card.order,
                "overridden": card.overridden,
                "params": dict(card.params),
                "promo_tasks": list(card.promo_tasks),
                "template_of": card.template_of,
                "source": card.source,
            }
            for card in mode_meta.merged_cards(context.settings)
        ],
        "templates": [_template_view(v) for v in templates.values()],
        "builtin_templates": [
            _template_view(v) for v in mode_templates.builtin_templates().values()
        ],
        "template_bases": [
            _template_base_info(base)
            for base in SUPPORTED_MODES
            if base in mode_templates.BASE_BRIEF_KEYS
        ],
    }


def register(router: Router, context: AppContext) -> None:
    def list_modes(_params: dict[str, Any]) -> dict[str, Any]:
        return _list_modes(context)

    def update(params: dict[str, Any]) -> dict[str, Any]:
        mode = _known_builtin(params)
        fields = _validated_fields(params)
        if "label" in fields:
            _unique_label(context, mode, str(fields["label"]))
        overrides = mode_meta.apply_override(
            mode_meta.parse_overrides(context.settings), mode, fields
        )
        _persist(
            context,
            mode_meta.SETTINGS_KEY,
            json.dumps(overrides, ensure_ascii=False) if overrides else None,
        )
        return {"ok": True}

    def reset(params: dict[str, Any]) -> dict[str, Any]:
        mode = _known_builtin(params)
        overrides = mode_meta.clear_override(
            mode_meta.parse_overrides(context.settings), mode
        )
        _persist(
            context,
            mode_meta.SETTINGS_KEY,
            json.dumps(overrides, ensure_ascii=False) if overrides else None,
        )
        return {"ok": True}

    def create_template(params: dict[str, Any]) -> dict[str, Any]:
        label, desc = _label_and_desc(params, require_label=True)
        _unique_label(context, "", label or "")
        try:
            _validate_param_refs(params.get("params"))
            table, template = mode_templates.create(
                mode_templates.parse_templates(context.settings),
                base=str(params.get("base", "")),
                label=label or "",
                desc=desc,
                briefs=params.get("briefs"),
                params=params.get("params"),
                promo_tasks=params.get("promo_tasks"),
                policy=params.get("policy"),
                quality=params.get("quality"),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
        return {"ok": True, "mode": template.id}

    def update_template(params: dict[str, Any]) -> dict[str, Any]:
        mode = _known_template(context, params)
        label, desc = _label_and_desc(params, require_label=False)
        if label is not None:
            _unique_label(context, mode, label)
        try:
            _validate_param_refs(params.get("params"))
            table = mode_templates.update(
                mode_templates.parse_templates(context.settings),
                mode,
                label=label,
                desc=desc,
                briefs=params.get("briefs"),
                params=params.get("params"),
                promo_tasks=params.get("promo_tasks"),
                policy=params.get("policy"),
                quality=params.get("quality"),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
        return {"ok": True}

    def archive_template(params: dict[str, Any]) -> dict[str, Any]:
        """归档/恢复（软下架）：条目不删，历史方案照常按名渲染。"""
        mode = _known_template(context, params)
        try:
            table = mode_templates.set_archived(
                mode_templates.parse_templates(context.settings),
                mode,
                params.get("archived", True),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
        return {"ok": True}

    def duplicate_template(params: dict[str, Any]) -> dict[str, Any]:
        return _duplicate_template(context, params)

    def export_template(params: dict[str, Any]) -> dict[str, Any]:
        return _export_template(context, params)

    def import_template(params: dict[str, Any]) -> dict[str, Any]:
        return _import_template(context, params)

    def from_plan_template(params: dict[str, Any]) -> dict[str, Any]:
        return _from_plan_template(context, params)

    def validate_template(params: dict[str, Any]) -> dict[str, Any]:
        return _validate_template(context, params)

    router.register("modes.meta.list", list_modes)
    router.register("modes.meta.update", update)
    router.register("modes.meta.reset", reset)
    router.register("modes.template.create", create_template)
    router.register("modes.template.update", update_template)
    router.register("modes.template.archive", archive_template)
    router.register("modes.template.apply", lambda params: _apply_template(context, params))
    router.register("modes.template.reset_global", lambda _params: _reset_global(context))
    router.register("modes.template.duplicate", duplicate_template)
    router.register("modes.template.export", export_template)
    router.register("modes.template.import", import_template)
    router.register("modes.template.from_plan", from_plan_template)
    router.register("modes.template.validate", validate_template)


def _duplicate_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    source = str(params.get("mode", ""))
    if source not in mode_templates.all_templates(context.settings):
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知预设：{source}")
    label, desc = _label_and_desc(params, require_label=True)
    _unique_label(context, "", label or "")
    try:
        table, template = mode_templates.duplicate(
            mode_templates.parse_templates(context.settings),
            source,
            label=label or "",
            desc=desc if desc.strip() else None,
        )
    except ValueError as exc:
        raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
    _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
    return {"ok": True, "mode": template.id}


def _export_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    mode = str(params.get("mode", ""))
    template = mode_templates.all_templates(context.settings).get(mode)
    if template is None:
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知预设：{mode}")
    return mode_templates.export_payload(template)


def _import_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    data = params.get("template")
    if not isinstance(data, dict):
        raise RpcDomainError(_ERROR_INVALID_FIELD, "导入内容必须是模板对象")
    raw_id = data.get("id")
    if raw_id is not None and not isinstance(raw_id, str):
        raise RpcDomainError(_ERROR_INVALID_FIELD, "模板 id 必须是字符串")
    if isinstance(raw_id, str) and raw_id in (
        *SUPPORTED_MODES,
        *mode_templates.BUILTIN_TEMPLATES,
    ):
        raise RpcDomainError(_ERROR_INVALID_FIELD, f"内置模板不可被导入覆盖：{raw_id}")
    table = mode_templates.parse_templates(context.settings)
    if isinstance(raw_id, str) and raw_id in table:
        raise RpcDomainError(_ERROR_INVALID_FIELD, f"模板 id 已存在：{raw_id}")
    label, desc = _label_and_desc(data, require_label=True)
    _unique_label(context, "", label or "")
    try:
        _validate_param_refs(data.get("params"))
        table, template = mode_templates.create(
            table,
            base=str(data.get("base", "")),
            label=label or "",
            desc=desc,
            briefs=data.get("briefs"),
            params=data.get("params"),
            promo_tasks=data.get("promo_tasks"),
            policy=data.get("policy"),
            quality=data.get("quality"),
            template_id=raw_id if isinstance(raw_id, str) else None,
            version=(
                int(data["version"])
                if isinstance(data.get("version"), int)
                and not isinstance(data.get("version"), bool)
                and data["version"] > 0
                else 1
            ),
        )
    except ValueError as exc:
        raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
    _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
    return {"ok": True, "mode": template.id}


def _from_plan_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知方案：{plan_id}")
    try:
        plan = PlanData.model_validate(row["plan_data"])
    except Exception as exc:  # noqa: BLE001 - 坏方案数据转成域错误
        raise RpcDomainError(_ERROR_INVALID_FIELD, f"方案数据不可读：{exc}") from None
    resolved = mode_templates.resolve_plan(
        plan, context.settings, fallback_id=str(row.get("narration_mode") or "")
    )
    label, desc = _label_and_desc(params, require_label=True)
    _unique_label(context, "", label or "")
    try:
        _validate_param_refs(dict(resolved.params))
        table, template = mode_templates.create(
            mode_templates.parse_templates(context.settings),
            base=resolved.base,
            label=label or "",
            desc=desc,
            briefs=dict(resolved.briefs),
            params=dict(resolved.params),
            promo_tasks=list(resolved.promo_tasks),
            policy=dict(resolved.policy_overrides),
            quality=dict(resolved.quality),
        )
    except ValueError as exc:
        raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
    _persist(context, mode_templates.SETTINGS_KEY, mode_templates.dump(table))
    return {"ok": True, "mode": template.id}


def _validate_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """保存前干跑：校验字段并返回清洗后的可保存形态，不写库、不发号。"""
    fields = params.get("template")
    if not isinstance(fields, dict):
        raise RpcDomainError(_ERROR_INVALID_FIELD, "模板内容必须是对象")
    existing_id = params.get("mode")
    if existing_id is not None and not isinstance(existing_id, str):
        raise RpcDomainError(_ERROR_INVALID_FIELD, "mode 必须是字符串")
    table = mode_templates.parse_templates(context.settings)
    result = mode_templates.dry_run(
        table, fields, existing_id=existing_id if isinstance(existing_id, str) else None
    )
    return {
        "ok": bool(result.get("ok")),
        "problems": list(result.get("problems") or []),
        "template": result.get("template"),
        "diff": dict(result.get("diff") or {}),
    }


def _apply_template(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """套用一张出片预设（内置模式卡/内置出片模板卡/自定义模板）：参数写进全局（Path①）。

    切全局前先取工厂基线——首次改某个键时记下它的改前值（原本没有记 None），
    存进 ``modes.global_baseline_json``；这是「随时重置」能回出厂的唯一依据。
    已有基线的键不覆盖，保证还原到的是真正的出厂值而非「上一张预设」的值。
    """
    mode = str(params.get("mode", ""))
    preset_params = _preset_params(context, mode)
    if preset_params is None:
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知预设：{mode}")
    if not preset_params:
        raise RpcDomainError(_ERROR_INVALID_FIELD, "这张预设没有出片参数可套用")
    baseline = _load_baseline(context)
    for key, value in preset_params.items():
        if key not in baseline:
            baseline[key] = context.settings.get(key)
        _persist(context, key, value)
    _persist(context, GLOBAL_BASELINE_KEY, json.dumps(baseline, ensure_ascii=False))
    return {"ok": True, "applied": sorted(preset_params)}


def _reset_global(context: AppContext) -> dict[str, Any]:
    """把套用模板改过的全局配置恢复出厂：有基线值的回填、原本没有的删除。"""
    baseline = _load_baseline(context)
    if not baseline:
        return {"ok": True, "restored": []}
    for key, value in baseline.items():
        _persist(context, key, None if value is None else str(value))
    _persist(context, GLOBAL_BASELINE_KEY, None)
    return {"ok": True, "restored": sorted(baseline)}


#: 工厂基线快照的存储键：被模板改过的全局配置键 → 改前值（None=原本没有）。
GLOBAL_BASELINE_KEY = "modes.global_baseline_json"


def _load_baseline(context: AppContext) -> dict[str, str | None]:
    """读工厂基线；坏 JSON 或形状不合当没有（宁可重置不动，不可误删用户配置）。"""
    raw = context.settings.get(GLOBAL_BASELINE_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): (None if value is None else str(value)) for key, value in data.items()}


def _template_view(template: mode_templates.ModeTemplate) -> dict[str, Any]:
    """向导编辑一条模板时需要的全部：现值 + 该基础模式每张白名单卡的出厂文本。"""
    return {
        "mode": template.id,
        "base": template.base,
        "label": template.label,
        "desc": template.desc,
        "briefs": dict(template.briefs),
        "params": dict(template.params),
        "promo_tasks": list(template.promo_tasks),
        "brief_defaults": mode_templates.brief_defaults(template.base),
        "archived": template.archived,
        "version": template.version,
        "source": template.source,
        "policy": dict(template.policy),
        "quality": dict(template.quality),
    }


def _template_base_info(base: str) -> dict[str, Any]:
    """向导「选基础模式」后展开的可覆盖卡：键、出厂文本、卡名——卡名与提示词两栏
    里是同一张（登记表单源），用户在两处看到的名字一致。"""
    keys = mode_templates.BASE_BRIEF_KEYS[base]
    policy = policy_of(base)
    return {
        "mode": base,
        "brief_keys": list(keys),
        "brief_defaults": mode_templates.brief_defaults(base),
        "brief_titles": {key: llm_prompts.SPEC_BY_KEY[key].title for key in keys},
        "cost_keys": list(policy.costs),
        "cost_defaults": dict(policy.costs),
        "l2_rules": list(policy.l2),
    }


def _known_builtin(params: dict[str, Any]) -> str:
    mode = str(params.get("mode", ""))
    try:
        spec_of(mode)
    except KeyError:
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知内置模式：{mode}") from None
    return mode


def _known_template(context: AppContext, params: dict[str, Any]) -> str:
    mode = str(params.get("mode", ""))
    if mode not in mode_templates.parse_templates(context.settings):
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知预设：{mode}")
    return mode


def _preset_params(context: AppContext, mode: str) -> dict[str, str] | None:
    """取一张预设（内置模式卡 / 内置出片模板卡 / 自定义模板）当前绑定的出片参数；
    未知卡 id 返回 None。三者对称：都能挂可编辑、可重置的出片参数包。"""
    if mode in SUPPORTED_MODES:
        fields = mode_meta.parse_overrides(context.settings).get(mode, {})
        params = fields.get("params")
        return dict(params) if isinstance(params, dict) else {}
    template = mode_templates.all_templates(context.settings).get(mode)
    if template is not None:
        return dict(template.params)
    return None


#: 出片预设里会引用其它注册表的键：套用前必须确认引用值真实存在，否则存了个悬空 id、
#: 出片时静默回退，用户以为预设带了字幕风格/文案风格其实没带（“假控件”那类债）。
def _validate_param_refs(raw_params: object) -> None:
    if not isinstance(raw_params, dict):
        return
    preset = raw_params.get("subtitle.default_preset")
    if preset is not None and str(preset).strip():
        valid = {str(item.get("preset_id")) for item in subtitle_presets.list_presets()}
        if str(preset).strip() not in valid:
            raise ValueError(f"字幕预设不存在：{preset}（选了也不会生效，请重选）")
    style = raw_params.get("narration.style_id")
    if style is not None and str(style).strip():
        valid = {str(item.get("style_id")) for item in narration_styles.list_styles()} | {"auto"}
        if str(style).strip() not in valid:
            raise ValueError(f"解说风格不存在：{style}（选了也不会生效，请重选）")


def _label_and_desc(
    params: dict[str, Any], *, require_label: bool
) -> tuple[str | None, str]:
    """名字与副标题的写入口径（内置卡与变体共用一份）：缺省=None 不动，给了就校验。"""
    raw_label = params.get("label")
    if raw_label is None and require_label:
        raise RpcDomainError(_ERROR_INVALID_FIELD, "模式名不能为空")
    label: str | None = None
    if raw_label is not None:
        label = str(raw_label).strip()
        if not label:
            raise RpcDomainError(_ERROR_INVALID_FIELD, "模式名不能为空")
        if len(label) > mode_meta.LABEL_MAX_CHARS:
            raise RpcDomainError(
                _ERROR_INVALID_FIELD, f"模式名超出上限（{mode_meta.LABEL_MAX_CHARS} 字）"
            )
    desc = str(params.get("desc") or "").strip()
    if len(desc) > mode_meta.DESC_MAX_CHARS:
        raise RpcDomainError(
            _ERROR_INVALID_FIELD, f"副标题超出上限（{mode_meta.DESC_MAX_CHARS} 字）"
        )
    return label, desc


def _validated_fields(params: dict[str, Any]) -> dict[str, object]:
    """逐字段校验；缺省字段不动现覆盖。与默认同值的削平在 mode_meta.apply_override。"""
    label, desc = _label_and_desc(params, require_label=False)
    fields: dict[str, object] = {}
    if label is not None:
        fields["label"] = label
    if params.get("desc") is not None:
        fields["desc"] = desc
    hidden = params.get("hidden")
    if hidden is not None:
        fields["hidden"] = bool(hidden)
    order = params.get("order")
    if order is not None:
        if not isinstance(order, int) or isinstance(order, bool) or order < 0:
            raise RpcDomainError(_ERROR_INVALID_FIELD, "排序必须是自然数")
        fields["order"] = int(order)
    raw_params = params.get("params")
    if raw_params is not None:
        try:
            clean_params = mode_templates.validate_params(raw_params)
            _validate_param_refs(clean_params)
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        fields["params"] = clean_params
    raw_tasks = params.get("promo_tasks")
    if raw_tasks is not None:
        try:
            fields["promo_tasks"] = list(mode_templates.validate_promo_tasks(raw_tasks))
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
    return fields


def _unique_label(context: AppContext, mode: str, label: str) -> None:
    """卡片名全表唯一：进度行/失败行是按名字对回卡片的（PlanQueue），重名会串。"""
    labels = mode_meta.merged_labels(context.settings)
    owner = next((key for key, text in labels.items() if text == label and key != mode), None)
    if owner is not None:
        raise RpcDomainError(_ERROR_INVALID_FIELD, f"已有同名卡片：{label}")


def _persist(context: AppContext, key: str, payload: str | None) -> None:
    """库与运行时快照两张卡一起动：出片链路读快照，不读库。None=删键。"""
    if payload is not None:
        settings_repo.set_value(context.conn, key, payload)
        context.settings[key] = payload
    else:
        settings_repo.delete_value(context.conn, key)
        context.settings.pop(key, None)
