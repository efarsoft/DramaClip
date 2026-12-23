"""角色命名建议 RPC：解析全篇、列出、采纳落映射、忽略。

与 ``analysis_speakers``（手动术语表/改名）互补：这一组是系统根据对白给出的
**待确认建议**。采纳才写 ``speaker.mapping`` 并重建故事档案；解析本身不碰映射。
"""

from __future__ import annotations

from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import character_resolve_flow
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_INVALID_PARAMS = -32207


def register(router: Router, context: AppContext) -> None:
    router.register(
        "analysis.character_suggestions",
        lambda params: list_suggestions(context, params),
    )
    router.register(
        "analysis.character_resolve",
        lambda params: resolve(context, params),
    )
    router.register(
        "analysis.character_resolve_ai",
        lambda params: resolve_ai(context, params),
    )
    router.register(
        "analysis.character_adopt",
        lambda params: adopt(context, params),
    )
    router.register(
        "analysis.character_dismiss",
        lambda params: dismiss(context, params),
    )


def _project_id(context: AppContext, params: dict[str, Any]) -> str:
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return project_id


def _keys(params: dict[str, Any]) -> list[str] | None:
    keys = params.get("keys")
    if keys is None:
        return None
    if not isinstance(keys, list) or not all(isinstance(item, str) for item in keys):
        raise RpcDomainError(_ERR_INVALID_PARAMS, "keys 必须是字符串数组")
    return keys


def list_suggestions(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _project_id(context, params)
    status = params.get("status")
    if status is not None and status not in ("pending", "adopted", "dismissed"):
        raise RpcDomainError(_ERR_INVALID_PARAMS, "status 取值非法")
    try:
        items = character_resolve_flow.list_suggestions(
            context, project_id, status=status
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_INVALID_PARAMS, str(exc)) from exc
    return {"suggestions": items}


def resolve(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _project_id(context, params)
    try:
        return character_resolve_flow.resolve(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_INVALID_PARAMS, str(exc)) from exc


def resolve_ai(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _project_id(context, params)
    try:
        return character_resolve_flow.resolve_ai(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_INVALID_PARAMS, str(exc)) from exc


def adopt(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _project_id(context, params)
    keys = _keys(params)
    all_pending = bool(params.get("all_pending", False))
    rebuild_bible = params.get("rebuild_bible", True)
    if not isinstance(rebuild_bible, bool):
        rebuild_bible = True
    try:
        return character_resolve_flow.adopt(
            context,
            project_id,
            keys,
            all_pending=all_pending,
            rebuild_bible=rebuild_bible,
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_INVALID_PARAMS, str(exc)) from exc


def dismiss(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _project_id(context, params)
    keys = _keys(params) or []
    try:
        return character_resolve_flow.dismiss(context, project_id, keys)
    except ValueError as exc:
        raise RpcDomainError(_ERR_INVALID_PARAMS, str(exc)) from exc
