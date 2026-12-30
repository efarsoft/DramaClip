"""story 命名空间：故事理解与反推（只读 MVP）。

沿用 `analysis` 命名空间注册（方法名 `analysis.story_understanding` 等），
不新开 RPC 命名空间。本层只读已有分析产物，不覆盖 story_bible 与人物映射，
不提供改写/新剧生成入口。
"""

from __future__ import annotations

from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import story_flow
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_NO_ANALYSIS = -32203


def story_understanding(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """读故事理解（无则 present=false），stale 由服务端按分析快照哈希现算。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return story_flow.render_for_api(story_flow.status(context, project_id))


def rebuild_story_understanding(
    context: AppContext, params: dict[str, Any]
) -> dict[str, Any]:
    """按当前分析快照重算故事理解并落库（确定性证据层，零 LLM）。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    try:
        record = story_flow.rebuild(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_NO_ANALYSIS, str(exc)) from exc
    return story_flow.render_for_api({**record, "present": True})


def export_story_understanding(
    context: AppContext, params: dict[str, Any]
) -> dict[str, Any]:
    """导出已生成的故事理解为 MD + JSON（写 data/exports/story/<剧名>/）。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    try:
        return story_flow.export(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_NO_ANALYSIS, str(exc)) from exc


def register(router: Router, context: AppContext) -> None:
    router.register(
        "analysis.story_understanding",
        lambda params: story_understanding(context, params),
    )
    router.register(
        "analysis.rebuild_story_understanding",
        lambda params: rebuild_story_understanding(context, params),
    )
    router.register(
        "analysis.export_story_understanding",
        lambda params: export_story_understanding(context, params),
    )
