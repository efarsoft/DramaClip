"""production_chain.* RPC：项目级自动链的建立、查询与人工介入动作。

当前只提供持久状态面：``start`` 落一条 enrolled 链并占用项目，``pause`` /
``resume`` / ``cancel`` 走生命周期白名单与版本 CAS。跨阶段后台推进（扫集、分析、
规划、导出、渲染守望）由对账器依据这些行执行，因此 ``start`` 成功只代表链已建立，
不代表导出已经开始。
"""

from __future__ import annotations

from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.flows import chain_reconcile
from dramaclip.flows import production_chain as lifecycle
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import INVALID_PARAMS, Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_CHAIN_NOT_FOUND = -32502
_ERR_CHAIN_CONFLICT = -32503

_TRIGGERS = {
    chains.TRIGGER_IMPORT,
    chains.TRIGGER_MANUAL,
    chains.TRIGGER_GATEWAY,
}


def register(router: Router, context: AppContext) -> None:
    router.register("production_chain.start", lambda params: start(context, params))
    router.register("production_chain.get", lambda params: get_chain(context, params))
    router.register("production_chain.list", lambda params: list_chains(context, params))
    router.register("production_chain.pause", lambda params: pause(context, params))
    router.register("production_chain.resume", lambda params: resume(context, params))
    router.register("production_chain.cancel", lambda params: cancel(context, params))


def _require_project(context: AppContext, params: dict[str, Any]) -> str:
    project_id = str(params.get("project_id") or "").strip()
    if not project_id:
        raise RpcDomainError(INVALID_PARAMS, "project_id 不能为空")
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return project_id


def _optional_object(params: dict[str, Any], key: str) -> dict[str, Any]:
    value = params.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RpcDomainError(INVALID_PARAMS, f"{key} 必须是对象")
    return value


def _optional_version(params: dict[str, Any], current: int) -> int:
    raw = params.get("expected_version")
    if raw is None:
        return current
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise RpcDomainError(INVALID_PARAMS, "expected_version 必须是非负整数")
    return raw


def _load_chain(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    chain_id = str(params.get("chain_id") or "").strip()
    if not chain_id:
        raise RpcDomainError(INVALID_PARAMS, "chain_id 不能为空")
    chain = chains.get(context.conn, chain_id)
    if chain is None:
        raise RpcDomainError(_ERR_CHAIN_NOT_FOUND, f"自动链不存在: {chain_id}")
    project_id = params.get("project_id")
    if project_id and chain["project_id"] != str(project_id):
        # 跨项目访问按不存在处理，不借错误差异暴露其他项目的链 id。
        raise RpcDomainError(_ERR_CHAIN_NOT_FOUND, f"自动链不存在: {chain_id}")
    return chain


def start(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """建立一条 enrolled 链；同项目已有未终结链时回 -32503 并指向占用者。"""
    project_id = _require_project(context, params)

    trigger = str(params.get("trigger") or chains.TRIGGER_MANUAL)
    if trigger not in _TRIGGERS:
        raise RpcDomainError(
            INVALID_PARAMS,
            f"trigger 必须是 {sorted(_TRIGGERS)} 之一",
        )
    settings = _optional_object(params, "settings")
    scope = _optional_object(params, "scope")

    try:
        return chains.create(
            context.conn,
            project_id,
            trigger_source=trigger,
            settings=settings,
            scope=scope,
        )
    except chains.ActiveChainExists as exc:
        raise RpcDomainError(
            _ERR_CHAIN_CONFLICT,
            f"该项目已有进行中的自动链（{exc.active_chain_id}），请先继续、暂停或取消它",
        ) from None


def get_chain(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    return _load_chain(context, params)


def list_chains(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = _require_project(context, params)
    return {"chains": chains.list_by_project(context.conn, project_id)}


def _transition(
    context: AppContext,
    params: dict[str, Any],
    *,
    target: str,
    clear_stop_reason: bool = False,
    clear_waiting: bool = False,
    ack_selfcheck: bool = False,
) -> dict[str, Any]:
    chain = _load_chain(context, params)

    # 已在目标态：幂等返回当前快照，不制造一次无意义的版本递增。
    if chain["status"] == target:
        return chain

    try:
        lifecycle.ensure_transition(chain["status"], target)
        expected = _optional_version(params, chain["version"])
        # 自检未达标被召回后，人工点「继续」即视为核对放行：写放行标记，下一轮
        # 渲染守望据此按已完成结算，不被同一批红项反复召回。
        totals = None
        if ack_selfcheck and chain.get("stop_reason") == chain_reconcile.REASON_SELFCHECK_FAILED:
            totals = {**(chain.get("totals") or {}), chain_reconcile.SELFCHECK_ACK_KEY: True}
        return chains.update_state(
            context.conn,
            chain["id"],
            expected,
            status=target,
            reset_stop_reason=clear_stop_reason,
            totals=totals,
            # waiting 是待人工收件箱快照；用户显式继续即视为已接手，清空旧阻断项，
            # 否则同一原因会在收件箱里一直挂着（问题若仍在，下轮对账会重新写入）。
            waiting=[] if clear_waiting else None,
        )
    except lifecycle.InvalidTransition as exc:
        raise RpcDomainError(_ERR_CHAIN_CONFLICT, str(exc)) from None
    except chains.ChainVersionConflict:
        raise RpcDomainError(
            _ERR_CHAIN_CONFLICT,
            "链状态已被其他操作推进，请刷新后重试",
        ) from None


def pause(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    return _transition(context, params, target=chains.STATUS_PAUSED)


def resume(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    return _transition(
        context,
        params,
        target=chains.STATUS_RUNNING,
        clear_stop_reason=True,
        clear_waiting=True,
        ack_selfcheck=True,
    )


def cancel(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    return _transition(context, params, target=chains.STATUS_CANCELLED)
