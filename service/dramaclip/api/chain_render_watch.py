"""自动链 rendering 阶段：守望本批导出渲染终态并结算链。

导出提交成功不等于成片完成：只有 ``completed`` 且带产物路径的导出行才计入可交付
成片。仍有 pending/running 时不写链（避免轮询空转推高版本）；全部终态后：

- 至少一条成片：链进入 done，失败条计数与错误摘要落 totals，供成片库 / 作业中心定位
  重试，不因部分失败把已有成片挡在「待处理」；
- 零成片且有失败：按致命错误 / 连败阈值归约原因并转 waiting_human；
- 全部被取消或根本没有导出：转 waiting_human 由人确认，不假装完成。

结算只依赖 exports / plans 持久行与链版本 CAS，daemon 重启或重复 tick 不会重复发
完成结论：进入 done / waiting_human 后链不再被可运行扫描捞起。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.chain_reconciler import AdvanceResult
from dramaclip.engines.exporter import selfcheck as selfcheck_mod
from dramaclip.flows import autopilot, job_errors
from dramaclip.flows import chain_reconcile as decide_mod
from dramaclip.flows import production_chain as lifecycle
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import production_chains as chains

#: 零成片且为普通渲染失败（未达连败阈值、非致命）时的召回码。
REASON_RENDER_FAILED = "render_failed"

#: 本批导出全部被取消、没有可交付成片。
REASON_RENDER_CANCELLED = "render_all_cancelled"

#: rendering 阶段找不到任何本批导出行（状态与提交记录不一致）。
REASON_RENDER_EMPTY = "render_empty"

#: 本批成片自检判红、默认不自动交付时的召回码（同 flows.chain_reconcile 口径）。
REASON_SELFCHECK_FAILED = decide_mod.REASON_SELFCHECK_FAILED

#: 人工在成片库核对后点「继续」的放行标记：写进 totals，重跑渲染守望时据此放行。
SELFCHECK_ACK_KEY = decide_mod.SELFCHECK_ACK_KEY

OUTCOME_DONE = "done"

_ACTIVE_STATUSES = (exports_repo.STATUS_PENDING, exports_repo.STATUS_RUNNING)


def _batch_exports(
    conn: Any, project_id: str, batch_id: str
) -> list[dict[str, Any]]:
    plan_ids = {
        plan["id"]
        for plan in plans_repo.list_by_batch(conn, project_id, batch_id)
    }
    if not plan_ids:
        return []
    return [
        row
        for row in exports_repo.list_by_project(conn, project_id)
        if row.get("narration_plan_id") in plan_ids
    ]


def _classify(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {
        "active": [],
        "completed": [],
        "failed": [],
        "cancelled": [],
    }
    for row in rows:
        status = row.get("status")
        if status in _ACTIVE_STATUSES:
            buckets["active"].append(row)
        elif status == exports_repo.STATUS_COMPLETED and row.get("output_path"):
            buckets["completed"].append(row)
        elif status == exports_repo.STATUS_FAILED:
            buckets["failed"].append(row)
        elif status == exports_repo.STATUS_CANCELLED:
            buckets["cancelled"].append(row)
    return buckets


def _error_digest(failed: list[dict[str, Any]]) -> list[dict[str, str]]:
    digest: list[dict[str, str]] = []
    for row in failed[:10]:
        digest.append(
            {
                "export_id": str(row.get("id") or ""),
                "error": str(row.get("error") or "渲染失败")[:200],
            }
        )
    return digest


def _selfcheck_failed_labels(rows: list[dict[str, Any]]) -> list[str]:
    """把本批自检判红的成片汇总成人读项名（去重、保序）；解析不了就不列。"""
    labels: list[str] = []
    for row in rows:
        raw = row.get("selfcheck")
        payload: Any = raw
        if isinstance(raw, str):
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = None
        if not isinstance(payload, dict):
            continue
        for label in selfcheck_mod.failed_labels(payload):
            if label not in labels:
                labels.append(label)
    return labels


def _commit_terminal(
    context: Any,
    chain: dict[str, Any],
    *,
    status: str,
    totals: dict[str, Any],
    waiting: list[dict[str, Any]] | None = None,
    stop_reason: str | None = None,
) -> dict[str, Any]:
    """CAS 提交终态；版本冲突时重读，若人工已暂停 / 取消则尊重并返回最新链。"""
    current = chain
    for _attempt in range(2):
        if not lifecycle.can_transition(current["status"], status):
            return current
        changes: dict[str, Any] = {
            "expected_version": current["version"],
            "status": status,
            "stage": chains.STAGE_RENDERING,
            "totals": totals,
        }
        if waiting is not None:
            changes["waiting"] = waiting
        if stop_reason is not None:
            changes["stop_reason"] = stop_reason
        try:
            return chains.update_state(context.conn, current["id"], **changes)
        except chains.ChainVersionConflict:
            latest = chains.get(context.conn, current["id"])
            if latest is None:
                raise chains.ChainNotFound(current["id"]) from None
            current = latest
    return current


def _notify(context: Any, level: str, message: str) -> None:
    notifier = getattr(context, "notifier", None)
    log = getattr(notifier, "log", None)
    if callable(log):
        log(level, message)


def _wait(
    context: Any,
    chain: dict[str, Any],
    *,
    reason_code: str,
    message: str,
    totals: dict[str, Any],
    refs: dict[str, str] | None = None,
) -> AdvanceResult:
    waiting = lifecycle.upsert_waiting(
        chain.get("waiting"), reason_code, message, refs=refs
    )
    updated = _commit_terminal(
        context,
        chain,
        status=chains.STATUS_WAITING_HUMAN,
        totals=totals,
        waiting=waiting,
        stop_reason=reason_code,
    )
    _notify(context, "warn", message)
    return AdvanceResult(decide_mod.WAIT_HUMAN, updated, chain.get("export_batch_id"))


def run_render_phase(
    context: Any,
    chain: dict[str, Any],
    *,
    policy: autopilot.AutopilotPolicy | None = None,
) -> AdvanceResult:
    """守望一条 rendering 链的本批导出终态并结算；在途时 STAY。"""
    if chain["status"] in decide_mod.HUMAN_OR_TERMINAL_STATUSES:
        return AdvanceResult(decide_mod.NOOP, chain, chain.get("export_batch_id"))

    project_id = str(chain["project_id"])
    batch_id = chain.get("export_batch_id") or chain.get("plan_batch_id") or ""
    totals = dict(chain.get("totals") or {})
    if not batch_id:
        return _wait(
            context,
            chain,
            reason_code=decide_mod.REASON_PLAN_STATE_UNKNOWN,
            message="渲染守望缺少导出批次游标",
            totals=totals,
        )

    buckets = _classify(_batch_exports(context.conn, project_id, batch_id))
    if buckets["active"]:
        return AdvanceResult(decide_mod.STAY, chain, batch_id, "rendering")

    completed = buckets["completed"]
    failed = buckets["failed"]
    cancelled = buckets["cancelled"]
    totals["rendered_completed"] = len(completed)
    totals["render_failed"] = len(failed)
    totals["render_cancelled"] = len(cancelled)

    if completed:
        red = [row for row in completed if str(row.get("selfcheck_state") or "") == "failed"]
        acked = bool(totals.get(SELFCHECK_ACK_KEY))
        if red and not acked:
            if failed:
                totals["render_errors"] = _error_digest(failed)
            totals["selfcheck_failed"] = len(red)
            labels = _selfcheck_failed_labels(red)
            detail = f"（{'、'.join(labels)}）" if labels else ""
            return _wait(
                context,
                chain,
                reason_code=REASON_SELFCHECK_FAILED,
                message=(
                    f"{len(red)} 条成片自检未达标{detail}，默认不自动交付；"
                    "请到成片库核对后点「继续」放行"
                ),
                totals=totals,
            )
        if failed:
            totals["render_errors"] = _error_digest(failed)
        updated = _commit_terminal(
            context, chain, status=chains.STATUS_DONE, totals=totals
        )
        message = f"自动出片完成：{len(completed)} 条成片"
        if failed:
            message += f"，{len(failed)} 条渲染失败可在成片库重试"
        _notify(context, "info", message)
        return AdvanceResult(OUTCOME_DONE, updated, batch_id, message)

    if failed:
        reason = job_errors.STOP_FAILURE_CIRCUIT
        message = f"{len(failed)} 条导出渲染失败，已暂停等待处理"
        if any(job_errors.is_fatal_message(str(row.get("error") or "")) for row in failed):
            reason = job_errors.STOP_FATAL
            message = "导出渲染遇到鉴权 / 磁盘等不可恢复错误，已暂停"
        else:
            pol = policy or autopilot.load_policy(
                getattr(context, "settings", None) or {}
            )
            if len(failed) < pol.failure_limit:
                reason = REASON_RENDER_FAILED
        # 仅普通渲染失败挂首个失败方案供回审查定位；致命鉴权/磁盘与连败熔断是
        # 环境或连续失败口径，挂某个方案会把系统问题误标成该方案的责任。
        refs: dict[str, str] | None = None
        if reason == REASON_RENDER_FAILED:
            plan_id = next(
                (
                    str(row["narration_plan_id"])
                    for row in failed
                    if row.get("narration_plan_id")
                ),
                None,
            )
            if plan_id:
                refs = {"plan_id": plan_id}
        return _wait(
            context,
            chain,
            reason_code=reason,
            message=message,
            totals=totals,
            refs=refs,
        )

    if cancelled:
        return _wait(
            context,
            chain,
            reason_code=REASON_RENDER_CANCELLED,
            message="本批导出均被取消，没有可交付成片",
            totals=totals,
        )

    return _wait(
        context,
        chain,
        reason_code=REASON_RENDER_EMPTY,
        message="未找到本批导出记录，无法确认渲染结果",
        totals=totals,
    )
