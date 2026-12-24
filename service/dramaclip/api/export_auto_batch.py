"""export.auto_batch：无人值守 / 批量自动导出的 RPC 入口。

与一键单条 ``export.quick_cut`` 的分工：quick_cut 只选评分最高的一条；本入口
面向「自动出片」档位与 agent 批次链，按规划批次（或显式 id 列表）在服务端执行
每批条数硬顶、在途导出幂等、同形态近重复成本软闸与致命错误即停，并返回分组
汇总。真正建导出记录与投递渲染仍走 ``export.submit``，内容守卫与音色判定不另造。

桌面端每批上限可由设置调小；这里只保留一个较大的服务端绝对硬顶，防止异常调用
一次传入超大数量连续产生合成 / 渲染 / 磁盘成本。完整费用与速率熔断在后续版本。
"""

from __future__ import annotations

from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import auto_export as auto_export_flow
from dramaclip.flows.autopilot import MAX_BATCH_EXPORTS_HARD
from dramaclip.transport.rpc import INVALID_PARAMS, RpcDomainError

#: 单次自动批量提交的服务端绝对上限（无论客户端传多大）；与自动链预算策略同一真相。
_HARD_MAX_EXPORTS = MAX_BATCH_EXPORTS_HARD


def _cap(raw: Any) -> int:
    if raw is None:
        return auto_export_flow.DEFAULT_MAX_EXPORTS
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise RpcDomainError(INVALID_PARAMS, "max_exports 必须是整数")
    if not 1 <= raw <= _HARD_MAX_EXPORTS:
        raise RpcDomainError(
            INVALID_PARAMS,
            f"max_exports 必须在 1..{_HARD_MAX_EXPORTS} 之间",
        )
    return raw


def auto_batch(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id") or "").strip()
    if not project_id:
        raise RpcDomainError(INVALID_PARAMS, "project_id 不能为空")

    cap = _cap(params.get("max_exports"))
    batch_id = params.get("batch_id")
    raw_plan_ids = params.get("plan_ids")

    if batch_id:
        # 按批次：仓储读取本批方案，并装配跨批已导出近重复基准。
        return auto_export_flow.run_auto_export_for_batch(
            context,
            project_id,
            str(batch_id),
            max_exports=cap,
        )

    if isinstance(raw_plan_ids, list) and raw_plan_ids:
        plan_ids = list(dict.fromkeys(str(item) for item in raw_plan_ids))
        return auto_export_flow.run_auto_export(
            context,
            plan_ids=plan_ids,
            expected_project_id=project_id,
            max_exports=cap,
        )

    raise RpcDomainError(
        INVALID_PARAMS,
        "必须提供 batch_id 或非空 plan_ids（二选一）",
    )
