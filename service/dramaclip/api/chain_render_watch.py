"""自动链 rendering 阶段：守望本批导出渲染终态并结算链。

导出提交成功不等于成片完成：只有 ``completed`` 且带产物路径的导出行才计入可交付
成片。仍有 pending/running 时不写链（避免轮询空转推高版本）；全部终态后：

- 至少一条成片：链进入 done，失败条计数与错误摘要落 totals，供成片库 / 作业中心定位
  重试，不因部分失败把已有成片挡在「待处理」；交付的好片顺带把逐平台发布包落到
  成片旁的 `.publish.json`，免去人工再点一次导出发布物料；
- 成片自检判红且同批有通过自检的好片：好片照常结算交付，红片记明待核对、默认不自动交付；
  全批判红则在重规划预算内自动退回规划换角度重生成，预算耗尽才转 waiting_human；
- 零成片且有失败：按致命错误 / 连败阈值归约原因并转 waiting_human；
- 全部被取消或根本没有导出：转 waiting_human 由人确认，不假装完成。

结算只依赖 exports / plans 持久行与链版本 CAS，daemon 重启或重复 tick 不会重复发
完成结论：进入 done / waiting_human 后链不再被可运行扫描捞起。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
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

#: 自检判红且仍有重规划预算：退回规划阶段换角度重生成一轮。
OUTCOME_REPLAN = "replan"

#: 普通渲染失败在重试预算内：重投失败导出，链留在 rendering 等新一轮终态。
OUTCOME_RETRY = "retry"

#: 渲染失败自动重试预算（轮）默认值与硬顶，设置键 autopilot.max_render_retries。
_DEFAULT_MAX_RENDER_RETRIES = 1
_MAX_RENDER_RETRIES_HARD = 3

#: totals 里记录渲染失败自动重试轮数与本轮重投导出 id 的键。
RENDER_RETRY_ROUNDS_KEY = "render_retry_rounds"
RENDER_RETRY_IDS_KEY = "last_render_retry_ids"

_LOGGER = logging.getLogger("dramaclip.chain_render_watch")

#: 自动重规划预算（轮）的兜底值，与无人值守策略同一口径。
_DEFAULT_MAX_REPLANS = 1

#: totals 里记录重规划轮数 / 待排除方案 / 原因的键，与 flows.chain_reconcile 同一口径。
REPLAN_ROUNDS_KEY = getattr(decide_mod, "REPLAN_ROUNDS_KEY", "replan_rounds")
PENDING_EXCLUDE_PLAN_IDS_KEY = getattr(
    decide_mod, "PENDING_EXCLUDE_PLAN_IDS_KEY", "pending_exclude_plan_ids"
)
LAST_REPLAN_REASON_KEY = "last_replan_reason"
REPLAN_REASON_SELFCHECK = "selfcheck_failed"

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


def _commit_replan(
    context: Any,
    chain: dict[str, Any],
    totals: dict[str, Any],
) -> dict[str, Any] | None:
    """把链退回规划阶段并清掉旧批次游标（CAS）；用户已暂停 / 取消则不迁回。"""
    current = chain
    for _attempt in range(2):
        if current["status"] not in (chains.STATUS_RUNNING, chains.STATUS_ENROLLED):
            return None
        try:
            return chains.update_state(
                context.conn,
                current["id"],
                current["version"],
                stage=chains.STAGE_PLANNING,
                plan_batch_id=None,
                export_batch_id=None,
                totals=totals,
                waiting=[],
                reset_stop_reason=True,
            )
        except chains.ChainVersionConflict:
            latest = chains.get(context.conn, current["id"])
            if latest is None:
                raise chains.ChainNotFound(current["id"]) from None
            current = latest
    return None


def _replan_after_selfcheck(
    context: Any,
    chain: dict[str, Any],
    *,
    red: list[dict[str, Any]],
    totals: dict[str, Any],
    max_replans: int,
) -> AdvanceResult | None:
    """全批成片自检判红时在预算内退回规划换角度重生成；预算耗尽返回 None。"""
    rounds = int(totals.get(REPLAN_ROUNDS_KEY) or 0)
    if rounds >= max_replans:
        return None
    plan_ids: list[str] = []
    for row in red:
        plan_id = str(row.get("narration_plan_id") or "").strip()
        if plan_id and plan_id not in plan_ids:
            plan_ids.append(plan_id)
    next_round = rounds + 1
    # 在副本上记重规划账：提交未落库时调用方手里的 totals 不能带着假轮次去叫人。
    planned = dict(totals)
    planned[REPLAN_ROUNDS_KEY] = next_round
    planned[PENDING_EXCLUDE_PLAN_IDS_KEY] = plan_ids
    planned[LAST_REPLAN_REASON_KEY] = REPLAN_REASON_SELFCHECK
    updated = _commit_replan(context, chain, planned)
    if updated is None:
        return None
    totals[REPLAN_ROUNDS_KEY] = next_round
    totals[PENDING_EXCLUDE_PLAN_IDS_KEY] = plan_ids
    totals[LAST_REPLAN_REASON_KEY] = REPLAN_REASON_SELFCHECK
    message = f"成片自检未达标，已自动换角度重新生成（第 {next_round} 轮）"
    _notify(context, "info", message)
    return AdvanceResult(OUTCOME_REPLAN, updated, None, message)


def _retry_failed_before_settle(
    context: Any,
    chain: dict[str, Any],
    batch_id: str,
    *,
    failed: list[dict[str, Any]],
    totals: dict[str, Any],
    policy: autopilot.AutopilotPolicy | None,
) -> AdvanceResult | None:
    """同批已有成片但另有失败条：普通失败仍在预算内先自动重投，再等终态结算。"""
    if not failed:
        return None
    if any(job_errors.is_fatal_message(str(row.get("error") or "")) for row in failed):
        return None
    pol = policy or autopilot.load_policy(getattr(context, "settings", None) or {})
    if len(failed) >= pol.failure_limit:
        return None
    return _retry_render_failures(
        context, chain, batch_id, failed=failed, totals=totals
    )


def _archive_publish_packs(
    context: Any, rows: list[dict[str, Any]]
) -> list[str]:
    """交付成片时把逐平台发布包落到成片旁的 `.publish.json`（增强项，失败不挡结算）。"""
    from dramaclip.api import narration as narration_api

    archived: list[str] = []
    for row in rows:
        export_id = str(row.get("id") or "").strip()
        plan_id = str(row.get("narration_plan_id") or "").strip()
        output_path = str(row.get("output_path") or "").strip()
        if not export_id or not plan_id or not output_path:
            continue
        try:
            pack = narration_api.publish_pack(context, {"plan_id": plan_id})
            payload = {
                "schema": "dramaclip.publish_pack.v1",
                "export_id": export_id,
                "plan_id": plan_id,
                "project_id": str(row.get("project_id") or ""),
                **pack,
            }
            Path(output_path).with_suffix(".publish.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001 - 发布物料是增强项，失败不挡成片结算
            _LOGGER.debug("归档发布物料失败 export_id=%s", export_id, exc_info=True)
            continue
        archived.append(export_id)
    return archived


def _settle_completed(
    context: Any,
    chain: dict[str, Any],
    batch_id: str,
    *,
    completed: list[dict[str, Any]],
    failed: list[dict[str, Any]],
    totals: dict[str, Any],
    policy: autopilot.AutopilotPolicy | None,
) -> AdvanceResult:
    """本批已有成片时的结算：自检判红只约束红片本身，不拖住已通过自检的好片。"""
    retried = _retry_failed_before_settle(
        context,
        chain,
        batch_id,
        failed=failed,
        totals=totals,
        policy=policy,
    )
    if retried is not None:
        return retried
    red = [row for row in completed if str(row.get("selfcheck_state") or "") == "failed"]
    passed = len(completed) - len(red)
    acked = bool(totals.get(SELFCHECK_ACK_KEY))
    if not red:
        totals.pop("selfcheck_failed", None)
        totals.pop("selfcheck_failed_export_ids", None)
    if red and not acked:
        if failed:
            totals["render_errors"] = _error_digest(failed)
        totals["selfcheck_failed"] = len(red)
        totals["selfcheck_failed_export_ids"] = [str(row.get("id") or "") for row in red]
        labels = _selfcheck_failed_labels(red)
        detail = f"（{'、'.join(labels)}）" if labels else ""
        if passed > 0:
            archived = _archive_publish_packs(
                context,
                [r for r in completed if str(r.get("selfcheck_state") or "") != "failed"],
            )
            if archived:
                totals["publish_packs_archived"] = archived
            updated = _commit_terminal(
                context, chain, status=chains.STATUS_DONE, totals=totals
            )
            message = (
                f"自动出片完成：{passed} 条成片通过自检；{len(red)} 条自检未达标{detail}"
                "已标记待核对，不自动交付"
            )
            if archived:
                message += f"；发布物料已归档 {len(archived)} 份"
            if failed:
                retry_rounds = int(totals.get(RENDER_RETRY_ROUNDS_KEY) or 0)
                retry_note = f"（已自动重试 {retry_rounds} 轮）" if retry_rounds else ""
                message += f"；{len(failed)} 条渲染失败{retry_note}可在成片库重试"
            _notify(context, "info", message)
            return AdvanceResult(OUTCOME_DONE, updated, batch_id, message)
        pol = policy or autopilot.load_policy(getattr(context, "settings", None) or {})
        replanned = _replan_after_selfcheck(
            context,
            chain,
            red=red,
            totals=totals,
            max_replans=int(getattr(pol, "max_replans", _DEFAULT_MAX_REPLANS)),
        )
        if replanned is not None:
            return replanned
        latest = chains.get(context.conn, chain["id"]) or chain
        if latest["status"] not in (chains.STATUS_RUNNING, chains.STATUS_ENROLLED):
            # 退回规划未提交是用户暂停 / 取消抢先落了库：尊重现状，不再写待人工。
            return AdvanceResult(decide_mod.NOOP, latest, batch_id)
        rounds = int(totals.get(REPLAN_ROUNDS_KEY) or 0)
        prefix = f"已自动重新生成 {rounds} 轮，成片自检仍未达标：" if rounds else ""
        return _wait(
            context,
            chain,
            reason_code=REASON_SELFCHECK_FAILED,
            message=(
                f"{prefix}{len(red)} 条成片自检未达标{detail}，默认不自动交付；"
                "请到成片库核对后点「继续」放行"
            ),
            totals=totals,
        )
    if failed:
        totals["render_errors"] = _error_digest(failed)
    archived = _archive_publish_packs(context, completed)
    if archived:
        totals["publish_packs_archived"] = archived
    updated = _commit_terminal(context, chain, status=chains.STATUS_DONE, totals=totals)
    message = f"自动出片完成：{len(completed)} 条成片"
    if archived:
        message += f"；发布物料已归档 {len(archived)} 份"
    if failed:
        retry_rounds = int(totals.get(RENDER_RETRY_ROUNDS_KEY) or 0)
        retry_note = f"（已自动重试 {retry_rounds} 轮）" if retry_rounds else ""
        message += f"，{len(failed)} 条渲染失败{retry_note}可在成片库重试"
    _notify(context, "info", message)
    return AdvanceResult(OUTCOME_DONE, updated, batch_id, message)


def _max_render_retries(settings: Any) -> int:
    """读渲染失败自动重试预算；缺省走默认值并钳在硬顶内。"""
    raw = settings.get("autopilot.max_render_retries") if hasattr(settings, "get") else None
    try:
        value = int(raw) if raw not in (None, "") else _DEFAULT_MAX_RENDER_RETRIES
    except (TypeError, ValueError):
        value = _DEFAULT_MAX_RENDER_RETRIES
    return max(0, min(value, _MAX_RENDER_RETRIES_HARD))


def _retry_failed_exports(context: Any, failed: list[dict[str, Any]]) -> list[str]:
    """逐条走与手动重试同一入口重置并重新投递；单条被守卫拒绝不阻断同批其余。"""
    from dramaclip.api import export as export_api

    retried: list[str] = []
    for row in failed:
        export_id = str(row.get("id") or "").strip()
        if not export_id:
            continue
        try:
            export_api.retry(context, {"export_id": export_id})
        except Exception:  # noqa: BLE001 - 不可重试的行留待人工，不拖垮整批重试
            _LOGGER.debug("自动重试导出失败 export_id=%s", export_id, exc_info=True)
            continue
        retried.append(export_id)
    return retried


def _commit_render_retry(
    context: Any,
    chain: dict[str, Any],
    totals: dict[str, Any],
) -> dict[str, Any] | None:
    """累计重试轮次（CAS，不迁状态）；用户已暂停 / 取消则不写回。"""
    current = chain
    for _attempt in range(2):
        if current["status"] not in (chains.STATUS_RUNNING, chains.STATUS_ENROLLED):
            return None
        try:
            return chains.update_state(
                context.conn,
                current["id"],
                current["version"],
                stage=chains.STAGE_RENDERING,
                totals=totals,
            )
        except chains.ChainVersionConflict:
            latest = chains.get(context.conn, current["id"])
            if latest is None:
                raise chains.ChainNotFound(current["id"]) from None
            current = latest
    return None


def _retry_render_failures(
    context: Any,
    chain: dict[str, Any],
    batch_id: str,
    *,
    failed: list[dict[str, Any]],
    totals: dict[str, Any],
) -> AdvanceResult | None:
    """普通渲染失败在预算内自动重投失败导出；无预算或无可重试行时返回 None。"""
    rounds = int(totals.get(RENDER_RETRY_ROUNDS_KEY) or 0)
    if rounds >= _max_render_retries(getattr(context, "settings", None)):
        return None
    retried = _retry_failed_exports(context, failed)
    if not retried:
        return None
    next_round = rounds + 1
    planned = dict(totals)
    planned[RENDER_RETRY_ROUNDS_KEY] = next_round
    planned[RENDER_RETRY_IDS_KEY] = retried
    updated = _commit_render_retry(context, chain, planned)
    if updated is None:
        return None
    totals[RENDER_RETRY_ROUNDS_KEY] = next_round
    totals[RENDER_RETRY_IDS_KEY] = retried
    message = f"渲染失败，已自动重试 {len(retried)} 条导出（第 {next_round} 轮）"
    _notify(context, "info", message)
    return AdvanceResult(OUTCOME_RETRY, updated, batch_id, message)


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
        return _settle_completed(
            context,
            chain,
            batch_id,
            completed=completed,
            failed=failed,
            totals=totals,
            policy=policy,
        )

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
        if reason == REASON_RENDER_FAILED:
            retried = _retry_render_failures(
                context, chain, batch_id, failed=failed, totals=totals
            )
            if retried is not None:
                return retried
            rounds = int(totals.get(RENDER_RETRY_ROUNDS_KEY) or 0)
            if rounds:
                message = (
                    f"已自动重试 {rounds} 轮，{len(failed)} 条导出仍然渲染失败，"
                    "已暂停等待处理"
                )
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
