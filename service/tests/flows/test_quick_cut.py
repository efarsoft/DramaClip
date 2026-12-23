"""quick_cut 一键选片与准入：只选导出守卫能过的方案，拒绝给稳定原因码。

钉住的口径：
- 结构准入复用导出守卫（未就绪 / 空时间轴 / 缺文案），软提醒不拦选择；
- 音色是项目级结论：配音方案被音色故障拦下时，纯原片方案仍可选中，且同项目
  只探测一次；
- 选中后只调用一次导出提交，提交侧拒绝时不伪造成功；无候选时不产生导出副作用。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.flows import quick_cut
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _voiced_plan() -> PlanData:
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=1.25,
                audio="ducked",
                narration_id="n1",
                subtitle_text="第一段解说",
            )
        ],
        narration_texts=[
            NarrationText(id="n1", text="第一段解说", audio_path="tts/a.mp3", duration=1.25)
        ],
    )


def _original_plan() -> PlanData:
    return PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=1.0, audio="original")],
        narration_texts=[],
    )


def _empty_plan() -> PlanData:
    return PlanData(mode="full_narration", timeline=[], narration_texts=[])


def _missing_copy_plan() -> PlanData:
    # ducked 段引用了不存在的旁白槽：守卫按缺文案拒绝（不依赖空白文本能否过模型）。
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=1.0, audio="narration", narration_id="ghost"
            )
        ],
        narration_texts=[],
    )


def _row(
    plan: PlanData,
    *,
    pid: str = "p1",
    project_id: str = "proj1",
    status: str = "ready",
) -> dict[str, Any]:
    return {
        "id": pid,
        "project_id": project_id,
        "status": status,
        "narration_mode": plan.mode,
        "plan_data": plan.model_dump(),
    }


def _no_voice(_ctx: Any, _plan: PlanData, _pid: str) -> None:
    return None


def test_pick_skips_unready_and_selects_first_exportable() -> None:
    draft = _row(_voiced_plan(), pid="draft", status="draft")
    good = _row(_voiced_plan(), pid="good")

    selected, verdicts = quick_cut.pick_exportable(
        SimpleNamespace(), [draft, good], voice_checker=_no_voice
    )

    assert selected is not None and selected["id"] == "good"
    by_id = {v["plan_id"]: v for v in verdicts}
    assert by_id["draft"]["exportable"] is False
    assert by_id["draft"]["reason_code"] == "plan_not_ready"
    assert by_id["good"]["exportable"] is True


def test_soft_advisories_are_carried_but_do_not_block(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quick_cut, "advisories", lambda _plan: ["开场偏短"])
    row = _row(_voiced_plan())

    selected, verdicts = quick_cut.pick_exportable(
        SimpleNamespace(), [row], voice_checker=_no_voice
    )

    assert selected is not None and selected["id"] == "p1"
    assert verdicts[0]["exportable"] is True
    assert verdicts[0]["advisories"] == ["开场偏短"]


def test_empty_timeline_and_missing_copy_have_stable_codes() -> None:
    rows = [
        _row(_empty_plan(), pid="empty"),
        _row(_missing_copy_plan(), pid="nocopy"),
    ]

    calls = 0

    def counting_voice(*_a: Any) -> None:
        nonlocal calls
        calls += 1
        return None

    selected, verdicts = quick_cut.pick_exportable(
        SimpleNamespace(), rows, voice_checker=counting_voice
    )

    assert selected is None
    by_id = {v["plan_id"]: v for v in verdicts}
    assert by_id["empty"]["reason_code"] == "empty_timeline"
    assert by_id["nocopy"]["reason_code"] == "missing_copy"
    # 结构已拒，不应再做配音探测。
    assert calls == 0


def test_voice_failure_blocks_voiced_but_not_original_plan() -> None:
    voiced = _row(_voiced_plan(), pid="voiced")
    original = _row(_original_plan(), pid="original")
    checked: list[str] = []

    def checker(_ctx: Any, plan: PlanData, pid: str) -> str | None:
        checked.append(pid)
        return "音色不可用" if plan.narration_texts else None

    selected, verdicts = quick_cut.pick_exportable(
        SimpleNamespace(), [voiced, original], voice_checker=checker
    )

    assert selected is not None and selected["id"] == "original"
    by_id = {v["plan_id"]: v for v in verdicts}
    assert by_id["voiced"]["exportable"] is False
    assert by_id["voiced"]["reason_code"] == "voice_unavailable"
    # 纯原片方案不触发音色检查。
    assert checked == ["proj1"]


def test_voice_issue_is_cached_per_project() -> None:
    rows = [_row(_voiced_plan(), pid="a"), _row(_voiced_plan(), pid="b")]
    calls = 0

    def checker(*_a: Any) -> str:
        nonlocal calls
        calls += 1
        return "音色不可用"

    selected, verdicts = quick_cut.pick_exportable(
        SimpleNamespace(), rows, voice_checker=checker
    )

    assert selected is None
    assert calls == 1
    assert all(v["reason_code"] == "voice_unavailable" for v in verdicts)


def test_quick_export_submits_selected_once_and_returns_job() -> None:
    submitted: list[dict[str, Any]] = []

    def submitter(_ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
        submitted.append(params)
        return {
            "exports": [
                {"plan_id": "p1", "export_id": "e1", "job_id": "j1"}
            ],
            "rejected": [],
        }

    result = quick_cut.quick_export(
        SimpleNamespace(),
        rows=[_row(_voiced_plan())],
        voice_checker=_no_voice,
        submitter=submitter,
    )

    assert result["selected"] == "p1"
    assert result["exports"][0]["export_id"] == "e1"
    assert result["rejected"] == []
    assert submitted == [{"plan_ids": ["p1"]}]


def test_quick_export_without_candidate_does_not_submit() -> None:
    def submitter(*_a: Any) -> dict[str, Any]:
        raise AssertionError("无候选时不应调用导出提交")

    result = quick_cut.quick_export(
        SimpleNamespace(),
        rows=[_row(_empty_plan(), pid="empty")],
        voice_checker=_no_voice,
        submitter=submitter,
    )

    assert result["selected"] is None
    assert result["exports"] == []
    assert result["skipped"] == []
    assert result["rejected"][0]["plan_id"] == "empty"
    assert result["rejected"][0]["reason_code"] == "empty_timeline"


def test_quick_export_submit_rejection_is_not_reported_as_success() -> None:
    def submitter(_ctx: Any, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "exports": [],
            "rejected": [
                {
                    "plan_id": "p1",
                    "reason": "提交瞬间音色失效",
                    "reason_code": "voice_unavailable",
                }
            ],
        }

    result = quick_cut.quick_export(
        SimpleNamespace(),
        rows=[_row(_voiced_plan())],
        voice_checker=_no_voice,
        submitter=submitter,
    )

    assert result["selected"] is None
    assert result["exports"] == []
    assert result["rejected"][-1]["reason_code"] == "voice_unavailable"


def test_quick_export_reads_plan_ids_and_reports_missing(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    project_id = str(projects_repo.create(memory_db, "一键剧", str(tmp_path))["id"])
    plan = _voiced_plan()
    plan_id = str(
        plans_repo.create(
            memory_db,
            project_id,
            plan.mode,
            ["ep1"],
            plan.model_dump(),
            status="ready",
        )["id"]
    )
    submitted: list[str] = []

    def submitter(_ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
        submitted.extend(params["plan_ids"])
        return {
            "exports": [{"plan_id": plan_id, "export_id": "e", "job_id": "j"}],
            "rejected": [],
        }

    context = SimpleNamespace(conn=memory_db)
    result = quick_cut.quick_export(
        context,
        plan_ids=[plan_id, "missing-id", plan_id],
        voice_checker=_no_voice,
        submitter=submitter,
    )

    # 重复 id 去重；不存在的方案进 rejected；存在的真实 sqlite.Row 可被准入读取。
    assert submitted == [plan_id]
    assert result["selected"] == plan_id
    missing = [r for r in result["rejected"] if r["plan_id"] == "missing-id"]
    assert missing and missing[0]["reason_code"] == "plan_not_found"


def test_active_export_dedupes_and_does_not_submit_again() -> None:
    def submitter(*_a: Any) -> dict[str, Any]:
        raise AssertionError("已有在途导出时不应再次提交")

    result = quick_cut.quick_export(
        SimpleNamespace(),
        rows=[_row(_voiced_plan())],
        voice_checker=_no_voice,
        submitter=submitter,
        find_active=lambda _ctx, _pid: {"id": "ex-running", "status": "running"},
    )

    assert result["deduped"] is True
    assert result["selected"] == "p1"
    assert result["exports"] == [
        {"plan_id": "p1", "export_id": "ex-running", "job_id": None, "deduped": True}
    ]


def test_active_finder_error_fails_open_to_submit() -> None:
    def broken_finder(*_a: Any) -> dict[str, Any] | None:
        raise RuntimeError("db locked")

    submitted: list[str] = []

    def submitter(_ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
        submitted.extend(params["plan_ids"])
        return {"exports": [{"plan_id": "p1", "export_id": "e", "job_id": "j"}], "rejected": []}

    result = quick_cut.quick_export(
        SimpleNamespace(),
        rows=[_row(_voiced_plan())],
        voice_checker=_no_voice,
        submitter=submitter,
        find_active=broken_finder,
    )

    # 去重查询自身故障不得挡住正常出片提交。
    assert submitted == ["p1"]
    assert result["deduped"] is False
    assert result["exports"][0]["export_id"] == "e"


def test_find_active_by_plan_only_counts_pending_or_running(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    project_id = str(projects_repo.create(memory_db, "去重剧", str(tmp_path))["id"])
    plan = _voiced_plan()
    plan_id = str(
        plans_repo.create(
            memory_db, project_id, plan.mode, ["ep1"], plan.model_dump(), status="ready"
        )["id"]
    )

    export_id = exports_repo.create(memory_db, project_id, plan_id, plan.mode)
    active = exports_repo.find_active_by_plan(memory_db, plan_id)
    assert active is not None and active["id"] == export_id

    exports_repo.mark_running(memory_db, export_id)
    assert exports_repo.find_active_by_plan(memory_db, plan_id) is not None

    exports_repo.mark_completed(memory_db, export_id, str(tmp_path / "out.mp4"))
    assert exports_repo.find_active_by_plan(memory_db, plan_id) is None
