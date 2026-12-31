"""自动链 exporting 阶段：按预算与熔断调用批次导出，并推进到渲染守望。

本模块是 ``run_auto_export_for_batch`` 的持久编排外壳，不重写选片、去重、音色门禁
或提交逻辑（那些仍在 ``flows.auto_export`` / ``flows.quick_cut``）。它额外负责：

- 用 ``exports`` 持久行重算累计占用与单剧总帽剩余（重启可恢复，不靠内存计数）；
- 用 :func:`flows.autopilot.observe_export_batch` 归约连败 / 致命熔断；
- 把预算耗尽、熔断、音色或内容全拒等需要人的结论写入 ``waiting_json``；
- 候选已穷尽且无在途时把阶段推进到 rendering，交给渲染终态守望（后续阶段）。

重复 tick 安全：真实导出器对在途方案按 plan 去重、对近重复软跳过，因此周期调用
不会重复提交；没有新提交或失败时本模块不写 chain，避免轮询空转持续递增版本。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dramaclip.api.chain_reconciler import AdvanceResult
from dramaclip.flows import autopilot, job_errors
from dramaclip.flows import chain_reconcile as decide_mod
from dramaclip.flows import production_chain as lifecycle
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import production_chains as chains

#: 单剧导出总帽用尽且已无在途渲染：费用上限召回。
REASON_BUDGET_CAP = "export_budget_cap"

#: 本批没有任何方案被接受（音色 / 内容门禁 / 空候选），且库内无历史导出可守望。
REASON_NONE_ACCEPTED = "export_none_accepted"

#: 提交阶段候选已穷尽，进入渲染终态守望。
OUTCOME_RENDERING = "rendering"

#: 质量门整批拒稿且仍有重规划预算：回到 planning 阶段换角度再生成一轮。
OUTCOME_REPLAN = "replan"

_UNSET: Any = object()

_ACTIVE_EXPORT_STATUSES = (
    exports_repo.STATUS_PENDING,
    exports_repo.STATUS_RUNNING,
)

#: 从单批 summary 累计进 totals_json 的计数键。
_COUNT_KEYS = (
    "submitted",
    "deduped",
    "skipped",
    "rejected",
    "failed_transient",
    "failed_fatal",
)


def _default_exporter(
    context: Any, project_id: str, batch_id: str, *, max_exports: int
) -> dict[str, Any]:
    from dramaclip.flows.auto_export import run_auto_export_for_batch

    return run_auto_export_for_batch(
        context, project_id, batch_id, max_exports=max_exports
    )


def _voice_reason_code() -> str:
    # 与手动导出 / quick_cut 共用同一稳定码，避免编排层硬编码字符串漂移。
    from dramaclip.api import export as export_api

    return str(export_api.REASON_VOICE_UNAVAILABLE)


def _active_exports(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("status") in _ACTIVE_EXPORT_STATUSES]


def _metrics(result: dict[str, Any]) -> dict[str, Any]:
    summary = result.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    metrics: dict[str, Any] = {key: int(summary.get(key) or 0) for key in _COUNT_KEYS}
    metrics["stop_reason"] = result.get("stop_reason")
    metrics["summary"] = summary
    return metrics


def _merge_totals(
    totals: dict[str, Any],
    metrics: dict[str, Any],
    streak: int,
    used_after: int,
) -> dict[str, Any]:
    for key in _COUNT_KEYS:
        totals[key] = int(totals.get(key) or 0) + metrics[key]
    totals["failure_streak"] = streak
    totals["used"] = used_after
    totals["last_summary"] = metrics["summary"]
    return totals


def _commit(
    context: Any,
    chain: dict[str, Any],
    *,
    new_status: str | None = None,
    new_stage: str | None = None,
    waiting: list[dict[str, Any]] | None = None,
    stop_reason: str | None = None,
    totals: dict[str, Any] | None = None,
    export_batch_id: str | None = None,
    plan_batch_id: Any = _UNSET,
    set_stop_reason: bool = False,
) -> dict[str, Any]:
    """按版本 CAS 提交导出阶段状态；冲突时重读，人工已介入则放弃状态迁移。

    仅累计计数 / 游标更新（不传 new_status）时不做生命周期限制，用户暂停期间也能
    补记已发生的导出用量；要迁移到 waiting_human 时若最新状态已不允许（用户取消 /
    终态），尊重人工状态并返回最新链。
    """
    for _attempt in range(2):
        changes: dict[str, Any] = {"expected_version": chain["version"]}
        if (
            new_status is not None
            and new_status != chain["status"]
            and not lifecycle.can_transition(chain["status"], new_status)
        ):
            # 用户已暂停 / 取消或进入终态：不强行迁移，返回最新链由调用方决定。
            return chain
        if new_status is not None:
            changes["status"] = new_status
        if new_stage is not None:
            changes["stage"] = new_stage
        if waiting is not None:
            changes["waiting"] = waiting
        if set_stop_reason:
            changes["stop_reason"] = stop_reason
        if totals is not None:
            changes["totals"] = totals
        if export_batch_id is not None:
            changes["export_batch_id"] = export_batch_id
        if plan_batch_id is not _UNSET:
            changes["plan_batch_id"] = plan_batch_id

        try:
            return chains.update_state(context.conn, chain["id"], **changes)
        except chains.ChainVersionConflict:
            latest = chains.get(context.conn, chain["id"])
            if latest is None:
                raise chains.ChainNotFound(chain["id"]) from None
            chain = latest
    return chain


def _wait_human(
    context: Any,
    chain: dict[str, Any],
    reason_code: str,
    message: str,
    totals: dict[str, Any],
    export_batch_id: str,
    *,
    refs: dict[str, str] | None = None,
) -> AdvanceResult:
    waiting = lifecycle.upsert_waiting(
        chain.get("waiting"), reason_code, message, refs=refs
    )
    updated = _commit(
        context,
        chain,
        new_status=chains.STATUS_WAITING_HUMAN,
        new_stage=chains.STAGE_EXPORTING,
        waiting=waiting,
        stop_reason=reason_code,
        set_stop_reason=True,
        totals=totals,
        export_batch_id=export_batch_id,
    )
    return AdvanceResult(decide_mod.WAIT_HUMAN, updated, export_batch_id, message)


def _item_plan_id(item: dict[str, Any]) -> str | None:
    plan_id = item.get("plan_id")
    if plan_id is None:
        return None
    text = str(plan_id)
    return text or None


def _first_reason(
    result: dict[str, Any], keys: tuple[str, ...]
) -> tuple[str, str, str | None]:
    for bucket in keys:
        for item in result.get(bucket) or []:
            if isinstance(item, dict) and item.get("reason"):
                code = str(item.get("reason_code") or REASON_NONE_ACCEPTED)
                return code, str(item["reason"])[:300], _item_plan_id(item)
    return REASON_NONE_ACCEPTED, "本批没有可自动提交的导出方案", None


def _no_accept_reason(
    result: dict[str, Any],
) -> tuple[str, str, str | None]:
    rejected = [item for item in (result.get("rejected") or []) if isinstance(item, dict)]
    voice_code = _voice_reason_code()
    for item in rejected:
        if str(item.get("reason_code") or "") == voice_code:
            fallback = "存在缺少可用配音音色的方案"
            return (
                voice_code,
                str(item.get("reason") or fallback)[:300],
                _item_plan_id(item),
            )
    return _first_reason(result, ("rejected", "skipped"))


def _fatal_message(result: dict[str, Any]) -> str:
    for item in result.get("failures") or []:
        if isinstance(item, dict) and item.get("fatal") and item.get("error"):
            return str(item["error"])[:300]
    return "自动导出遇到不可恢复错误，已停止提交"


def _settle(
    context: Any,
    chain: dict[str, Any],
    *,
    result: dict[str, Any],
    metrics: dict[str, Any],
    circuit: autopilot.FailureCircuit,
    active_after: list[dict[str, Any]],
    used_after: int,
    totals: dict[str, Any],
    streak_before: int,
    failure_limit: int,
    max_replans: int,
    export_batch_id: str,
    batch_id: str,
) -> AdvanceResult:
    """熔断优先；否则按「无提交且无在途」区分全拒叫人 / 进入渲染守望 / 继续在途。"""
    if circuit.open:
        code = circuit.reason or job_errors.STOP_FAILURE_CIRCUIT
        message = (
            _fatal_message(result)
            if code == job_errors.STOP_FATAL
            else f"连续导出失败已达 {failure_limit} 次，已暂停自动提交，请检查后继续。"
        )
        return _wait_human(context, chain, code, message, totals, export_batch_id)

    if metrics["submitted"] == 0 and not active_after:
        if used_after == 0:
            rejected = [item for item in (result.get("rejected") or []) if isinstance(item, dict)]
            replan = autopilot.quality_replan_decision(
                rejected=rejected,
                replan_rounds=int(totals.get("replan_rounds") or 0),
                max_replans=max_replans,
            )
            if replan.allowed:
                totals[decide_mod.REPLAN_ROUNDS_KEY] = replan.next_round
                totals[decide_mod.PENDING_EXCLUDE_PLAN_IDS_KEY] = list(replan.plan_ids)
                totals["last_replan_reason"] = "quality_hold"
                updated = _commit(
                    context,
                    chain,
                    new_stage=chains.STAGE_PLANNING,
                    plan_batch_id=None,
                    totals=totals,
                    export_batch_id=export_batch_id,
                )
                return AdvanceResult(
                    OUTCOME_REPLAN,
                    updated,
                    None,
                    f"质量门未通过，已自动换角度重新生成（第 {replan.next_round} 轮）",
                )

            code, message, plan_id = _no_accept_reason(result)
            replan_rounds = int(totals.get(decide_mod.REPLAN_ROUNDS_KEY) or 0)
            if code in autopilot.REPLANABLE_REJECT_REASONS and replan_rounds > 0:
                prefix = f"已自动重新生成 {replan_rounds} 轮，仍未通过质量门："
                message = f"{prefix}{message}"[:300]
            # 仅内容/音色全拒这类能定位到具体方案的召回挂深链；预算/熔断/致命分支
            # 走各自 _wait_human，不把某个方案误标成整批停止的责任方。
            refs = {"plan_id": plan_id} if plan_id else None
            return _wait_human(
                context,
                chain,
                code,
                message,
                totals,
                export_batch_id,
                refs=refs,
            )

        updated = _commit(
            context,
            chain,
            new_stage=chains.STAGE_RENDERING,
            totals=totals,
            export_batch_id=export_batch_id,
        )
        return AdvanceResult(OUTCOME_RENDERING, updated, batch_id)

    has_increment = (
        metrics["submitted"] > 0
        or metrics["failed_transient"] > 0
        or metrics["failed_fatal"] > 0
        or circuit.streak != streak_before
    )
    if has_increment or not chain.get("export_batch_id"):
        updated = _commit(
            context, chain, totals=totals, export_batch_id=export_batch_id
        )
    else:
        # 纯在途去重 / 近重复跳过且无失败：不写 chain，避免轮询空转推高版本。
        updated = chain
    return AdvanceResult(decide_mod.STAY, updated, batch_id)


def run_export_phase(
    context: Any,
    chain: dict[str, Any],
    *,
    exporter: Callable[..., dict[str, Any]] | None = None,
    policy: autopilot.AutopilotPolicy | None = None,
) -> AdvanceResult:
    """对一条处于 exporting 的链执行一轮预算内自动提交与熔断判定。"""
    if chain["status"] in decide_mod.HUMAN_OR_TERMINAL_STATUSES:
        return AdvanceResult(decide_mod.NOOP, chain, chain.get("plan_batch_id"))

    project_id = str(chain["project_id"])
    batch_id = chain.get("plan_batch_id") or ""
    export_batch_id = chain.get("export_batch_id") or batch_id
    totals = dict(chain.get("totals") or {})

    if not batch_id:
        # exporting 必须由规划批推进而来；缺游标属于状态损坏，叫人而非盲目导出。
        return _wait_human(
            context,
            chain,
            decide_mod.REASON_PLAN_STATE_UNKNOWN,
            "导出阶段缺少规划批次游标",
            totals,
            export_batch_id,
        )

    pol = policy or autopilot.policy_for_chain(
        autopilot.load_policy(getattr(context, "settings", None) or {}),
        chain.get("settings"),
    )
    rows_before = exports_repo.list_by_project(context.conn, project_id)
    used_before = autopilot.count_export_usage(rows_before)
    active_before = _active_exports(rows_before)
    streak = int(totals.get("failure_streak") or 0)

    remaining = autopilot.batch_limit_for_remaining(
        requested_batch=pol.batch_exports,
        used=used_before,
        project_cap=pol.project_export_cap,
    )
    if remaining <= 0:
        # 总帽用尽：仍有在途时等收尾；全部终态后召回人工调整或手动导出。
        if active_before:
            return AdvanceResult(decide_mod.STAY, chain, batch_id, "budget_draining")
        message = (
            f"已达到单剧自动导出上限 {pol.project_export_cap} 条，剩余方案未自动提交；"
            "可在审查页手动导出或调整上限后继续。"
        )
        return _wait_human(
            context, chain, REASON_BUDGET_CAP, message, totals, export_batch_id
        )

    run = exporter or _default_exporter
    result = run(context, project_id, batch_id, max_exports=remaining)
    result = result if isinstance(result, dict) else {}
    metrics = _metrics(result)

    circuit = autopilot.observe_export_batch(
        previous_streak=streak,
        failure_limit=pol.failure_limit,
        submitted=metrics["submitted"],
        failed_transient=metrics["failed_transient"],
        stop_reason=metrics["stop_reason"],
    )

    # 导出器已提交并落 export_jobs；用量以数据库重算为准，不把返回计数当唯一真相。
    rows_after = exports_repo.list_by_project(context.conn, project_id)
    used_after = autopilot.count_export_usage(rows_after)
    active_after = _active_exports(rows_after)
    _merge_totals(totals, metrics, circuit.streak, used_after)

    return _settle(
        context,
        chain,
        result=result,
        metrics=metrics,
        circuit=circuit,
        active_after=active_after,
        used_after=used_after,
        totals=totals,
        streak_before=streak,
        failure_limit=pol.failure_limit,
        max_replans=pol.max_replans,
        export_batch_id=export_batch_id,
        batch_id=batch_id,
    )
