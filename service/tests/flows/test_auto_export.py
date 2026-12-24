"""自动批量导出编排：条数硬顶、在途去重、近重复成本软闸与致命即停。

钉住的分工：内容能不能渲仍由 quick_cut/export 守卫决定（rejected）；本模块的
skipped 是成本 / 授权策略，不是失败，也不阻止用户手动导出。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.engines.semantic.llm_client import LlmQuotaExceeded
from dramaclip.flows import auto_export, job_errors


def _clip(episode: str = "ep1", start: float = 0.0, end: float = 10.0) -> PlanData:
    return PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id=episode, start=start, end=end, audio="original"
            )
        ],
        narration_texts=[],
    )


def _empty_plan() -> PlanData:
    return PlanData(mode="raw_clip", timeline=[], narration_texts=[])


def _row(
    pid: str,
    plan: PlanData,
    *,
    angle: str | None = None,
    status: str = "ready",
) -> dict[str, Any]:
    return {
        "id": pid,
        "project_id": "proj1",
        "status": status,
        "narration_mode": plan.mode,
        "angle": angle or f"角度{pid}",
        "plan_data": plan.model_dump(),
    }


def _submitter(calls: list[str], *, fail: dict[str, Exception] | None = None):
    fail = fail or {}

    def submit(_ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
        pid = params["plan_ids"][0]
        calls.append(pid)
        if pid in fail:
            raise fail[pid]
        return {
            "exports": [{"plan_id": pid, "export_id": f"e-{pid}", "job_id": f"j-{pid}"}],
            "rejected": [],
        }

    return submit


def _run(rows, *, fail: dict[str, Exception] | None = None, **kwargs):
    calls: list[str] = []
    kwargs.setdefault("submitter", _submitter(calls, fail=fail))
    kwargs.setdefault("find_active", lambda *_a: None)
    result = auto_export.run_auto_export(
        object(), rows=rows, max_exports=kwargs.pop("max_exports", 3), **kwargs
    )
    return calls, result


def test_same_batch_duplicate_is_skipped_before_second_render() -> None:
    rows = [
        _row("a", _clip(), angle="角度A"),
        _row("b", _clip(), angle="角度B"),
    ]

    calls, result = _run(rows)

    assert calls == ["a"], "近重复的第二条不应再提交渲染"
    assert result["summary"]["submitted"] == 1
    skipped = result["skipped"]
    assert len(skipped) == 1
    item = skipped[0]
    assert item["plan_id"] == "b"
    assert item["reason_code"] == job_errors.SKIP_DUPLICATE
    assert item["overlap_max"] == 1.0
    assert item["matched"] == "角度A"
    assert result["failures"] == [] and result["stop_reason"] is None


def test_distinct_material_respects_max_exports_cap() -> None:
    rows = [_row(f"p{i}", _clip(episode=f"ep{i}")) for i in range(3)]

    calls, result = _run(rows, max_exports=2)

    assert calls == ["p0", "p1"]
    assert result["summary"]["submitted"] == 2
    capped = [s for s in result["skipped"] if s["reason_code"] == job_errors.SKIP_BATCH_LIMIT]
    assert [s["plan_id"] for s in capped] == ["p2"]


def test_blocker_is_rejected_without_consuming_export_quota() -> None:
    rows = [
        _row("bad", _empty_plan()),
        _row("good", _clip(episode="ep2")),
    ]

    calls, result = _run(rows, max_exports=1)

    assert calls == ["good"]
    assert result["summary"]["submitted"] == 1
    rejected = {r["plan_id"]: r["reason_code"] for r in result["rejected"]}
    assert rejected["bad"] == "empty_timeline"


def test_active_export_is_reused_and_does_not_consume_new_quota() -> None:
    rows = [_row("a", _clip(episode="ep1")), _row("b", _clip(episode="ep2"))]

    def finder(_ctx: Any, pid: str) -> dict[str, Any] | None:
        return {"id": "e-running"} if pid == "a" else None

    calls, result = _run(rows, max_exports=1, find_active=finder)

    assert calls == ["b"], "在途复用不产生新提交，也不占新导出名额"
    by_id = {e["plan_id"]: e for e in result["exports"]}
    assert by_id["a"]["deduped"] is True and by_id["a"]["export_id"] == "e-running"
    assert by_id["b"]["status"] == "submitted"
    assert result["summary"]["deduped"] == 1 and result["summary"]["submitted"] == 1


def test_completed_export_is_not_resubmitted_next_tick() -> None:
    """导出完成后没有在途记录，下一周期也不能把同一方案当新候选重渲。"""
    rows = [
        _row("a", _clip(episode="ep1")),
        _row("b", _clip(episode="ep2")),
    ]

    calls, result = _run(rows, exported_plan_ids={"a"})

    assert calls == ["b"]
    skipped = {item["plan_id"]: item for item in result["skipped"]}
    assert skipped["a"]["reason_code"] == job_errors.SKIP_ALREADY_EXPORTED
    assert result["summary"]["submitted"] == 1


def test_completed_plan_ids_only_counts_success_and_aliases_field() -> None:
    rows = [
        {"narration_plan_id": "done", "status": "completed"},
        {"plan_id": "done_alias", "status": "completed"},
        {"narration_plan_id": "running", "status": "running"},
        {"narration_plan_id": "failed", "status": "failed"},
        {"narration_plan_id": "cancelled", "status": "cancelled"},
        {"narration_plan_id": "done", "status": "completed"},
        {"narration_plan_id": "", "status": "completed"},
    ]

    assert auto_export.completed_plan_ids(rows) == {"done", "done_alias"}
    assert auto_export.completed_plan_ids(None) == set()


def test_fatal_submit_error_stops_chain_and_marks_rest() -> None:
    rows = [_row(f"p{i}", _clip(episode=f"ep{i}")) for i in range(3)]
    fail = {"p0": LlmQuotaExceeded("额度耗尽")}

    calls, result = _run(rows, max_exports=3, fail=fail)

    assert calls == ["p0"], "致命错误第一条即停，不再尝试后续"
    assert result["stop_reason"] == job_errors.STOP_FATAL
    assert result["summary"]["failed_fatal"] == 1
    assert result["failures"][0]["fatal"] is True
    stopped = {s["plan_id"]: s["reason_code"] for s in result["skipped"]}
    assert stopped == {"p1": job_errors.SKIP_STOPPED, "p2": job_errors.SKIP_STOPPED}


def test_nonfatal_submit_error_continues_remaining() -> None:
    rows = [_row(f"p{i}", _clip(episode=f"ep{i}")) for i in range(3)]
    fail = {"p0": RuntimeError("connection reset")}

    calls, result = _run(rows, max_exports=3, fail=fail)

    assert calls == ["p0", "p1", "p2"]
    assert result["summary"]["failed_transient"] == 1
    assert result["summary"]["submitted"] == 2
    assert result["stop_reason"] is None


def test_duplicate_soft_gate_can_be_disabled() -> None:
    rows = [_row("a", _clip()), _row("b", _clip())]

    calls, result = _run(rows, dedupe_duplicates=False)

    assert calls == ["a", "b"]
    assert result["summary"]["submitted"] == 2
    assert result["skipped"] == []


def test_history_export_is_duplicate_baseline() -> None:
    rows = [_row("new", _clip(episode="ep1"))]
    history = [("历史爆款", _clip(episode="ep1"))]

    calls, result = _run(rows, history=history)

    assert calls == []
    item = result["skipped"][0]
    assert item["reason_code"] == job_errors.SKIP_DUPLICATE
    assert item["matched"] == "历史爆款"


def test_find_duplicate_ignores_cross_form_and_distinct_material() -> None:
    same = auto_export.find_duplicate(
        _clip(), [("同形态", _clip())]
    )
    assert same is not None and same[1] == 1.0

    other_form = _clip().model_copy(update={"promo_task": "promo"})
    assert auto_export.find_duplicate(other_form, [("x", _clip())]) is None

    distinct = auto_export.find_duplicate(
        _clip(episode="ep9"), [("x", _clip(episode="ep1"))]
    )
    assert distinct is None


def test_build_history_filters_status_batch_dedup_and_bad_rows() -> None:
    export_rows = [
        {"narration_plan_id": "done_old", "status": "completed"},
        {"narration_plan_id": "running_old", "status": "running"},
        {"narration_plan_id": "failed_old", "status": "failed"},
        {"narration_plan_id": "in_batch", "status": "completed"},
        {"narration_plan_id": "done_old", "status": "completed"},
        {"narration_plan_id": "broken", "status": "completed"},
    ]
    plan_rows = {
        "done_old": _row("done_old", _clip(episode="ep_old"), angle="旧成片"),
        "running_old": _row("running_old", _clip(episode="ep_run")),
        "in_batch": _row("in_batch", _clip()),
        "broken": {"id": "broken", "plan_data": None},
    }

    history = auto_export.build_export_history(
        export_rows,
        lambda pid: plan_rows.get(pid),
        exclude_plan_ids={"in_batch"},
    )

    labels = [label for label, _plan in history]
    assert labels == ["旧成片", "角度running_old"]


def test_build_history_respects_limit_and_loader_errors() -> None:
    export_rows = [
        {"narration_plan_id": f"p{i}", "status": "completed"} for i in range(5)
    ]

    def loader(pid: str):
        if pid == "p0":
            raise RuntimeError("db locked")
        return _row(pid, _clip(episode=pid))

    history = auto_export.build_export_history(export_rows, loader, limit=2)

    assert len(history) == 2
    assert [label for label, _ in history] == ["角度p1", "角度p2"]
