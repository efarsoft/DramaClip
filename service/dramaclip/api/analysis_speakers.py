"""角色名归一 RPC（0.2.8 F 线）：术语表 / 影响预览 / 一次应用。

自 api/analysis.py 拆出：三条 RPC 都要扫全剧 asr_segments 并可能写 project settings，
是独立的一摊事，不该把 analysis.py 撑过文件行帽（876）。本模块只做参数校验与错误码
翻译，业务在 flows/speaker_rename_flow.py。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import speaker_rename_flow
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

# 与 api/analysis.py 同码（同一命名空间的错误码表，见 protocol/schemas/common.json）
_ERR_PROJECT_NOT_FOUND = -32101
_ERR_MAPPING_INVALID = -32207


def register(router: Router, context: AppContext) -> None:
    router.register(
        "analysis.speaker_alias_table", lambda params: speaker_alias_table(context, params)
    )
    router.register(
        "analysis.speaker_rename_preview", lambda params: speaker_rename_preview(context, params)
    )
    router.register(
        "analysis.speaker_rename_apply", lambda params: speaker_rename_apply(context, params)
    )


def _project_id(context: AppContext, params: dict[str, Any]) -> str:
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return project_id


def speaker_alias_table(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """术语表读写：无 `aliases` = 读；带 = 只存表、**不动映射**。

    存表与落键拆开是有意的：先勾名字（可以存草稿），看清影响后再应用。
    """
    project_id = _project_id(context, params)
    aliases = params.get("aliases")
    if aliases is None:
        return {
            "aliases": speaker_rename_flow.read_table(context, project_id),
            "inventory": speaker_rename_flow.inventory(context, project_id),
        }
    if not isinstance(aliases, dict):
        raise RpcDomainError(_ERR_MAPPING_INVALID, "aliases 必须是对象（角色标签 → 真名）")
    cleaned = {
        str(key).strip(): str(value).strip()
        for key, value in aliases.items()
        if str(key).strip() and str(value).strip()
    }
    projects_repo.update_settings(
        context.conn,
        project_id,
        {speaker_rename_flow.ALIAS_TABLE_KEY: json.dumps(cleaned, ensure_ascii=False)},
    )
    return {"aliases": cleaned, "inventory": speaker_rename_flow.inventory(context, project_id)}


def speaker_rename_preview(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """影响预览：哪几集、多少句、会覆盖谁、会不会把两个人并成一个（不落库）。"""
    project_id = _project_id(context, params)
    aliases = _aliases_param(params, context, project_id)
    return speaker_rename_flow.preview(context, project_id, aliases)


def speaker_rename_apply(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """一次应用（原子）：写术语表 + 集内称呼键；不重算剧集档案，过期由哈希现算。"""
    project_id = _project_id(context, params)
    aliases = _aliases_param(params, context, project_id)
    try:
        return speaker_rename_flow.apply(context, project_id, aliases)
    except ValueError as exc:
        raise RpcDomainError(_ERR_MAPPING_INVALID, str(exc)) from exc


def _aliases_param(params: dict[str, Any], context: AppContext, project_id: str) -> dict[str, str]:
    """`aliases` 缺省 = 用已存的术语表（前端「先存草稿、再应用」不用重传）。"""
    aliases = params.get("aliases")
    if aliases is None:
        return speaker_rename_flow.read_table(context, project_id)
    if not isinstance(aliases, dict):
        raise RpcDomainError(_ERR_MAPPING_INVALID, "aliases 必须是对象（角色标签 → 真名）")
    return {str(key): str(value) for key, value in aliases.items()}
