"""export.quick_cut：一键选优导出的 RPC 入口。

只做协议入参校验与项目归属边界；选片、配音/可渲染准入、在途去重与汇总都在
``flows.quick_cut``，真正建导出与投递仍走 ``export.submit``，保证手动与自动
两条路径共用同一套导出守卫和副作用。
"""

from __future__ import annotations

from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import quick_cut as quick_cut_flow
from dramaclip.transport.rpc import RpcDomainError


def quick_cut(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    # 延迟导入导出域：复用同一组 JSON-RPC 错误码，同时避开与 api.export 的环。
    from dramaclip.api import export as export_api

    project_id = str(params.get("project_id") or "").strip()
    if not project_id:
        raise RpcDomainError(export_api._ERR_NO_PLANS, "project_id 不能为空")  # noqa: SLF001

    raw = params.get("plan_ids")
    if not isinstance(raw, list) or not raw:
        raise RpcDomainError(export_api._ERR_NO_PLANS, "plan_ids 必须是非空数组")

    plan_ids = list(dict.fromkeys(str(item) for item in raw))
    return quick_cut_flow.quick_export(
        context,
        plan_ids=plan_ids,
        expected_project_id=project_id,
    )
