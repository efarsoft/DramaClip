"""无人值守 / 批量自动导出的选择、成本前软闸与汇总。

与手动导出、一键样片的分工：

- 「这条能不能渲」（未就绪、空时间轴、缺文案、音色不可用）复用 :mod:`quick_cut`
  的准入结论与 ``export.submit`` 守卫，本模块不另造一套内容分级；
- 本模块只决定「自动档这一批替用户花多少 TTS / 渲染成本」：每批条数硬顶、在途
  导出幂等复用、同形态近重复在花钱前跳过，以及提交期致命错误第一条即停。

所有 ``skipped`` 都是成本 / 授权策略而非内容门禁：它们不进导出失败、不推高规划
连续失败计数，用户在审查页手动导出任意非 blocker 方案时仍可提交。网关自动链必须
显式调用并给较小的 ``max_exports``，桌面手动单条 / 所选导出不走这里的条数与重复闸。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dramaclip.engines.narration import overlap
from dramaclip.engines.narration.models import PlanData
from dramaclip.flows import export_gate, job_errors, quick_cut

#: 自动批量导出的初始保守上限（条 / 批）。完整费用 / 时长预算与速率熔断在后续版本。
DEFAULT_MAX_EXPORTS = 3

#: 作为跨批近重复基准的导出状态：在途与已完成都已产生（或承诺）合成 / 渲染成本。
_HISTORY_EXPORT_STATUSES = ("pending", "running", "completed")

#: 已成功出片的导出状态：同一 plan 不再被自动循环重复提交。
_DONE_EXPORT_STATUSES = ("completed",)


def completed_plan_ids(export_rows: list[dict[str, Any]] | None) -> set[str]:
    """已有成功导出的方案 id 集合（按 narration_plan_id/plan_id 兼容取值）。

    自动链按周期对账，在途去重只挡 pending/running；导出完成后若没有这层终态
    记忆，下一轮会把同一方案当新候选再次渲染。失败/取消不计入——它们仍交由
    重试与熔断策略处理。
    """
    done: set[str] = set()
    for row in export_rows or []:
        status = str(quick_cut._field(row, "status") or "")  # noqa: SLF001
        if status not in _DONE_EXPORT_STATUSES:
            continue
        pid = str(
            quick_cut._field(row, "narration_plan_id")  # noqa: SLF001
            or quick_cut._field(row, "plan_id")  # noqa: SLF001
            or ""
        )
        if pid:
            done.add(pid)
    return done

#: 近重复历史基准最多回看多少条有效导出，避免把项目全量历史拖进两两比较。
DEFAULT_HISTORY_LIMIT = 20

# (context, params) -> export.submit 的批量结果形状
Submitter = Callable[[Any, dict[str, Any]], dict[str, Any]]
# (context, plan_id) -> 在途导出记录或 None
ActiveFinder = Callable[[Any, str], dict[str, Any] | None]
# (label, plan)：历史 / 本批已选定方案，作为近重复比较基准
LabeledPlan = tuple[str, PlanData]


def _parse_plan(row: Any) -> PlanData | None:
    try:
        return PlanData.model_validate(quick_cut._field(row, "plan_data"))  # noqa: SLF001
    except (TypeError, ValueError, KeyError):
        return None


def _verdict_rejection(verdict: dict[str, Any]) -> dict[str, Any]:
    return {
        "plan_id": verdict["plan_id"],
        "reason": verdict.get("reason") or "方案不可导出",
        "reason_code": verdict.get("reason_code"),
        "advisories": verdict.get("advisories") or [],
    }


def _skip_item(
    plan_id: str,
    reason_code: str,
    reason: str,
    notes: list[str],
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "plan_id": plan_id,
        "reason_code": reason_code,
        "reason": reason,
        "advisories": notes,
    }
    if extra:
        item.update(extra)
    return item


def find_duplicate(
    plan: PlanData,
    others: list[LabeledPlan],
    *,
    limit: float = overlap.OVERLAP_LIMIT,
) -> tuple[str, float] | None:
    """与同形态基准里最像的一条超线时返回 ``(撞名标签, 重叠率)``，否则 None。

    自动成本闸只认同形态（模式 + 交付形态一致）的高 Jaccard 近重复；跨交付形态
    「同一条线的不同剪法」不在此跳过，换排 / 换窗的差异由规划层卡面标注重叠率。
    度量自身异常按不重复处理——软闸故障不该挡住正常导出。
    """
    best_ratio = 0.0
    best_label = ""
    form = (plan.mode, plan.promo_task or "")
    for label, other in others:
        if (other.mode, other.promo_task or "") != form:
            continue
        try:
            ratio = overlap.overlap(plan, other)
        except Exception:  # noqa: BLE001 - 重叠度量是增强，不影响导出主路径
            continue
        if ratio > limit and ratio > best_ratio:
            best_ratio, best_label = ratio, label
    if best_ratio <= limit:
        return None
    return best_label, best_ratio


def _gate_candidate(
    pid: str,
    plan: PlanData | None,
    label: str,
    notes: list[str],
    *,
    context: Any,
    find: ActiveFinder,
    chosen: list[LabeledPlan],
    history: list[LabeledPlan],
    dedupe_duplicates: bool,
    overlap_limit: float,
    submitted_new: int,
    cap: int,
    exported_ids: set[str] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """提交前的三道成本 / 幂等闸，返回 ``(动作, 已构造条目)``。

    动作：``dedup``（已有在途导出，复用）、``exported``（已成功导出，不重渲）、
    ``limit``（达本批上限）、``duplicate``（近重复软跳过）、``submit``（可发起新提交）。
    在途复用是已花成本的事实，优先于名额与重复判断，且不占新提交名额。
    """
    existing = quick_cut._find_active_export(find, context, pid)  # noqa: SLF001
    if existing is not None:
        return "dedup", {
            "plan_id": pid,
            "export_id": str(quick_cut._field(existing, "id") or ""),  # noqa: SLF001
            "job_id": None,
            "deduped": True,
            "status": "deduped",
            "warnings": notes,
        }

    if exported_ids and pid in exported_ids:
        return "exported", _skip_item(
            pid,
            job_errors.SKIP_ALREADY_EXPORTED,
            "该方案已成功导出，自动档不重复渲染；需要重导可在审查页手动导出",
            notes,
        )

    if submitted_new >= cap:
        return "limit", _skip_item(
            pid,
            job_errors.SKIP_BATCH_LIMIT,
            f"已达本批自动导出上限 {cap} 条，剩余方案本轮不自动提交",
            notes,
        )

    if dedupe_duplicates and plan is not None:
        hit = find_duplicate(plan, chosen + history, limit=overlap_limit)
        if hit is not None:
            other_label, ratio = hit
            return "duplicate", _skip_item(
                pid,
                job_errors.SKIP_DUPLICATE,
                f"与「{other_label}」取材重叠 {ratio:.0%}，自动档跳过以避免重复渲染；仍可手动导出",
                notes,
                extra={"overlap_max": ratio, "matched": other_label},
            )

    return "submit", None


def _attempt_submit(
    context: Any, pid: str, notes: list[str], do_submit: Submitter
) -> tuple[str, Any]:
    """发起单条导出提交，把结果归一成 ``(outcome, payload)``。

    outcome 为 ``submitted``（导出条目）、``rejected``（守卫拒绝条目列表）或
    ``error``（抛出的异常，由编排层判致命与否）。
    """
    try:
        result = do_submit(context, {"plan_ids": [pid]})
    except Exception as exc:  # noqa: BLE001 - 致命分类与是否停批由编排层决定
        return "error", exc

    accepted = list(result.get("exports") or [])
    if accepted:
        entry = accepted[0]
        return "submitted", {
            "plan_id": pid,
            "export_id": str(entry.get("export_id") or ""),
            "job_id": entry.get("job_id"),
            "deduped": bool(entry.get("deduped")),
            "status": "submitted",
            "warnings": notes,
        }

    rejected: list[dict[str, Any]] = []
    for item in result.get("rejected") or []:
        rejected.append({**item, "advisories": notes})
    if not rejected:
        rejected.append(
            _skip_item(pid, "submit_rejected", "导出提交未被接受", notes)
        )
    return "rejected", rejected


def _stopped_tail(
    evaluations: list[dict[str, Any]], start: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """致命停批后，把未评估候选按静态准入结论补成 skipped / rejected。"""
    skipped: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for rest in evaluations[start:]:
        pid = str(rest["plan_id"])
        notes = list(rest.get("advisories") or [])
        if rest.get("exportable"):
            skipped.append(_skip_item(
                pid, job_errors.SKIP_STOPPED,
                "自动链因不可恢复错误停止，该方案未尝试提交", notes,
            ))
        else:
            rejected.append(_verdict_rejection(rest))
    return skipped, rejected


def run_auto_export(
    context: Any,
    plan_ids: list[str] | None = None,
    *,
    rows: list[dict[str, Any]] | None = None,
    expected_project_id: str | None = None,
    max_exports: int = DEFAULT_MAX_EXPORTS,
    voice_checker: quick_cut.VoiceChecker | None = None,
    submitter: Submitter | None = None,
    find_active: ActiveFinder | None = None,
    history: list[LabeledPlan] | None = None,
    dedupe_duplicates: bool = True,
    overlap_limit: float = overlap.OVERLAP_LIMIT,
    exported_plan_ids: set[str] | None = None,
) -> dict[str, Any]:
    """按调用方排好的顺序自动提交至多 ``max_exports`` 条并分组汇总。

    在途复用不占名额，致命提交错误第一条即停、其余记 ``chain_stopped``；
    ``history`` 由调用方限定为近期同形态已导出方案。
    """
    cap = max(0, int(max_exports))
    do_submit = submitter or export_gate.default_submitter()
    find = find_active or quick_cut._default_active_finder  # noqa: SLF001
    history_base = list(history or [])

    candidates, load_rejected = quick_cut._load_candidates(  # noqa: SLF001
        context, plan_ids, rows=rows, expected_project_id=expected_project_id
    )
    _selected, evaluations = quick_cut.pick_exportable(
        context, candidates, voice_checker=voice_checker
    )
    row_by_id = {quick_cut._plan_id(row): row for row in candidates}  # noqa: SLF001

    exports: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = list(load_rejected)
    failures: list[dict[str, Any]] = []
    chosen: list[LabeledPlan] = []
    submitted_new = 0
    failed_transient = 0
    failed_fatal = 0
    stop_reason: str | None = None
    stopped_at: int | None = None

    for position, verdict in enumerate(evaluations):
        if stop_reason is not None:
            break
        pid = str(verdict["plan_id"])
        notes = list(verdict.get("advisories") or [])
        if not verdict.get("exportable"):
            rejected.append(_verdict_rejection(verdict))
            continue

        row = row_by_id.get(pid)
        plan = _parse_plan(row) if row is not None else None
        label = str(quick_cut._field(row, "angle") or pid) if row is not None else pid  # noqa: SLF001

        action, payload = _gate_candidate(
            pid, plan, label, notes,
            context=context, find=find, chosen=chosen, history=history_base,
            dedupe_duplicates=dedupe_duplicates, overlap_limit=overlap_limit,
            submitted_new=submitted_new, cap=cap, exported_ids=exported_plan_ids,
        )
        if action == "dedup":
            assert payload is not None  # dedup 闸必带已构造条目（仅 submit 返回 None）
            exports.append(payload)
            if plan is not None:
                chosen.append((label, plan))
            continue
        if action in ("duplicate", "limit", "exported"):
            assert payload is not None  # 软跳过闸必带已构造条目
            skipped.append(payload)
            continue

        outcome, result_payload = _attempt_submit(context, pid, notes, do_submit)
        if outcome == "error":
            exc = result_payload
            fatal = job_errors.is_fatal_job_error(exc)
            failures.append({
                "plan_id": pid,
                "error": str(exc),
                "fatal": fatal,
                "reason_code": job_errors.STOP_FATAL if fatal else "submit_error",
            })
            if fatal:
                failed_fatal += 1
                stop_reason = job_errors.STOP_FATAL
                stopped_at = position
                break
            failed_transient += 1
            continue
        if outcome == "submitted":
            exports.append(result_payload)
            submitted_new += 1
            if plan is not None:
                chosen.append((label, plan))
        else:
            rejected.extend(result_payload)

    if stop_reason is not None and stopped_at is not None:
        tail_skipped, tail_rejected = _stopped_tail(evaluations, stopped_at + 1)
        skipped.extend(tail_skipped)
        rejected.extend(tail_rejected)

    summary = {
        "candidates": len(candidates),
        "submitted": submitted_new,
        "deduped": sum(1 for item in exports if item.get("deduped")),
        "skipped": len(skipped),
        "rejected": len(rejected),
        "failed_transient": failed_transient,
        "failed_fatal": failed_fatal,
    }
    return {
        "exports": exports,
        "skipped": skipped,
        "rejected": rejected,
        "failures": failures,
        "summary": summary,
        "stop_reason": stop_reason,
    }


def build_export_history(
    export_rows: list[dict[str, Any]],
    plan_loader: Callable[[str], dict[str, Any] | None],
    *,
    exclude_plan_ids: set[str] | None = None,
    limit: int = DEFAULT_HISTORY_LIMIT,
) -> list[LabeledPlan]:
    """把近期在途 / 已完成导出还原成近重复比较基准 ``(标签, PlanData)``。

    ``export_rows`` 由调用方按时间倒序给出；本批方案通过 ``exclude_plan_ids``
    排除（批内重复由 ``chosen`` 处理，避免自己跟自己比）。方案已删或数据损坏的
    导出跳过，读取异常不影响自动导出主路径。
    """
    excluded = set(exclude_plan_ids or ())
    history: list[LabeledPlan] = []
    seen: set[str] = set()
    for export_row in export_rows or []:
        pid = str(
            quick_cut._field(export_row, "narration_plan_id")  # noqa: SLF001
            or quick_cut._field(export_row, "plan_id")  # noqa: SLF001
            or ""
        )
        status = str(quick_cut._field(export_row, "status") or "")  # noqa: SLF001
        if (
            not pid
            or pid in excluded
            or pid in seen
            or status not in _HISTORY_EXPORT_STATUSES
        ):
            continue
        seen.add(pid)
        try:
            plan_row = plan_loader(pid)
        except Exception:  # noqa: BLE001 - 历史基准是增强，读失败跳过该条
            continue
        plan = _parse_plan(plan_row)
        if plan is None:
            continue
        label = str(quick_cut._field(plan_row, "angle") or pid)  # noqa: SLF001
        history.append((label, plan))
        if len(history) >= limit:
            break
    return history


def run_auto_export_for_batch(
    context: Any,
    project_id: str,
    batch_id: str,
    *,
    max_exports: int = DEFAULT_MAX_EXPORTS,
    history_limit: int = DEFAULT_HISTORY_LIMIT,
    voice_checker: quick_cut.VoiceChecker | None = None,
    submitter: Submitter | None = None,
    find_active: ActiveFinder | None = None,
    dedupe_duplicates: bool = True,
) -> dict[str, Any]:
    """按规划批次读取本批方案与跨批导出历史后执行自动导出。

    供服务装配层 / 网关注入器调用：调用方只给项目与批次，仓储读取与历史装配在
    此闭合；提交、在途去重、音色与软闸行为与 :func:`run_auto_export` 完全一致。
    """
    from dramaclip.infra.storage.repos import exports as exports_repo
    from dramaclip.infra.storage.repos import plans as plans_repo

    conn = context.conn
    rows = plans_repo.list_by_batch(conn, project_id, batch_id)
    batch_ids = {quick_cut._plan_id(row) for row in rows}  # noqa: SLF001
    export_rows = exports_repo.list_by_project(conn, project_id)
    history = build_export_history(
        export_rows,
        lambda pid: plans_repo.get(conn, pid),
        exclude_plan_ids=batch_ids,
        limit=history_limit,
    )
    return run_auto_export(
        context,
        rows=rows,
        expected_project_id=project_id,
        max_exports=max_exports,
        voice_checker=voice_checker,
        submitter=submitter,
        find_active=find_active,
        history=history,
        dedupe_duplicates=dedupe_duplicates,
        exported_plan_ids=completed_plan_ids(export_rows),
    )
