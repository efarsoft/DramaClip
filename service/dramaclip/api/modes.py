"""modes 命名空间：模式卡元数据的查看与覆盖 + 变体的建/改/归档（0.2.9 A/C 批）。

默认值在 mode_meta，settings 的 ``modes.meta_json`` 只存真正改过的卡；写后同步
回填运行时快照 ``context.settings``——渲染层与出片链路读的都是它（prompts 命名
空间同一纪律）。needs/task_scoped 是派生值不收写入：那是 mode_vocab 的能力位，
不是卡片文案。

变体（C 批）住 ``modes.variants_json``：内置编排器 + 槽位 brief 覆盖。变体的
名字/副标题只走 ``modes.variant.update`` 一个写口（``modes.meta.update`` 只认内置
卡）——同一个字段两个写口，迟早改出两份真相。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import mode_meta, mode_variants
from dramaclip.engines.narration.mode_vocab import SUPPORTED_MODES, spec_of
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcDomainError

#: 本命名空间错误码：与本目录其他模块各自声明的既有做法一致。
_ERROR_UNKNOWN_MODE = -33001
_ERROR_INVALID_FIELD = -33002


def register(router: Router, context: AppContext) -> None:
    def list_modes(_params: dict[str, Any]) -> dict[str, Any]:
        variants = mode_variants.parse_variants(context.settings)
        return {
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
                    "variant_of": card.variant_of,
                }
                for card in mode_meta.merged_cards(context.settings)
            ],
            "variants": [_variant_view(v) for v in variants.values()],
            "variant_bases": [
                _variant_base_info(base)
                for base in SUPPORTED_MODES
                if base in mode_variants.BASE_BRIEF_KEYS
            ],
        }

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

    def create_variant(params: dict[str, Any]) -> dict[str, Any]:
        label, desc = _label_and_desc(params, require_label=True)
        _unique_label(context, "", label or "")
        try:
            table, variant = mode_variants.create(
                mode_variants.parse_variants(context.settings),
                base=str(params.get("base", "")),
                label=label or "",
                desc=desc,
                briefs=params.get("briefs"),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_variants.SETTINGS_KEY, mode_variants.dump(table))
        return {"ok": True, "mode": variant.id}

    def update_variant(params: dict[str, Any]) -> dict[str, Any]:
        mode = _known_variant(context, params)
        label, desc = _label_and_desc(params, require_label=False)
        if label is not None:
            _unique_label(context, mode, label)
        try:
            table = mode_variants.update(
                mode_variants.parse_variants(context.settings),
                mode,
                label=label,
                desc=desc,
                briefs=params.get("briefs"),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_variants.SETTINGS_KEY, mode_variants.dump(table))
        return {"ok": True}

    def archive_variant(params: dict[str, Any]) -> dict[str, Any]:
        """归档/恢复（软下架）：条目不删，历史方案照常按名渲染。"""
        mode = _known_variant(context, params)
        try:
            table = mode_variants.set_archived(
                mode_variants.parse_variants(context.settings),
                mode,
                params.get("archived", True),
            )
        except ValueError as exc:
            raise RpcDomainError(_ERROR_INVALID_FIELD, str(exc)) from None
        _persist(context, mode_variants.SETTINGS_KEY, mode_variants.dump(table))
        return {"ok": True}

    router.register("modes.meta.list", list_modes)
    router.register("modes.meta.update", update)
    router.register("modes.meta.reset", reset)
    router.register("modes.variant.create", create_variant)
    router.register("modes.variant.update", update_variant)
    router.register("modes.variant.archive", archive_variant)


def _variant_view(variant: mode_variants.ModeVariant) -> dict[str, Any]:
    """向导编辑一条变体时需要的全部：现值 + 该基础模式每张白名单卡的出厂文本。"""
    return {
        "mode": variant.id,
        "base": variant.base,
        "label": variant.label,
        "desc": variant.desc,
        "briefs": dict(variant.briefs),
        "brief_defaults": mode_variants.brief_defaults(variant.base),
        "archived": variant.archived,
    }


def _variant_base_info(base: str) -> dict[str, Any]:
    """向导「选基础模式」后展开的可覆盖卡：键、出厂文本、卡名——卡名与提示词两栏
    里是同一张（登记表单源），用户在两处看到的名字一致。"""
    keys = mode_variants.BASE_BRIEF_KEYS[base]
    return {
        "mode": base,
        "brief_keys": list(keys),
        "brief_defaults": mode_variants.brief_defaults(base),
        "brief_titles": {key: llm_prompts.SPEC_BY_KEY[key].title for key in keys},
    }


def _known_builtin(params: dict[str, Any]) -> str:
    mode = str(params.get("mode", ""))
    try:
        spec_of(mode)
    except KeyError:
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知内置模式：{mode}") from None
    return mode


def _known_variant(context: AppContext, params: dict[str, Any]) -> str:
    mode = str(params.get("mode", ""))
    if mode not in mode_variants.parse_variants(context.settings):
        raise RpcDomainError(_ERROR_UNKNOWN_MODE, f"未知变体：{mode}")
    return mode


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
