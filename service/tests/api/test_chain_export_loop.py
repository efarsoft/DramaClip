"""chain_export_loop：预算帽、连败/致命熔断、音色全拒与渲染阶段推进。

导出提交用可控假 exporter（在其中写真实 export_jobs 行，模拟提交落库），用量、
在途与终态全部从 exports 表重算；不接 ffmpeg / TTS。
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import chain_export_loop as loop
from dramaclip.api import chain_reconciler as reconciler
from dramaclip.api import export as export_api
from dramaclip.flows import autopilot, job_errors
from dramaclip.flows import chain_reconcile as decide
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo


@pytest.fixture
def ctx(memory_db: sqlite3.Connection) -> SimpleNamespace:
    return SimpleNamespace(conn=memory_db, settings={})


@pytest.fixture
def policy() -> autopilot.AutopilotPolicy:
    return autopilot.AutopilotPolicy(
        enabled=True,
        batch_exports=10,
        project_export_cap=100,
        failure_limit=3,
    )


def _project(conn: sqlite3.Connection) -> str:
    return projects_repo.create(conn, "剧 A", "/media/a")["id"]


def _plan(conn: sqlite3.Connection, pid: str, batch_id: str) -> str:
    return plans_repo.create(
        conn, pid, "quick_cut", ["ep-1"], {"hook": "开场"}, batch_id=batch_id
    )["id"]


def _export(
    conn: sqlite3.Connection,
    pid: str,
    plan_id: str,
    *,
    status: str = exports_repo.STATUS_PENDING,
) -> str:
    export_id = exports_repo.create(conn, pid, plan_id, "quick_cut")
    if status == exports_repo.STATUS_COMPLETED:
        exports_repo.mark_completed(conn, export_id, f"/out/{export_id}.mp4")
    elif status == exports_repo.STATUS_FAILED:
        exports_repo.mark_failed(conn, export_id, "boom")
    elif status == exports_repo.STATUS_RUNNING:
        exports_repo.mark_running(conn, export_id)
    return export_id


def _exporting_chain(
    conn: sqlite3.Connection,
    pid: str,
    batch_id: str,
    *,
    version: int = 0,
    totals: dict[str, Any] | None = None,
    export_batch_id: str | None = None,
    status: str = chains.STATUS_RUNNING,
) -> dict[str, Any]:
    chain = chains.create(conn, pid)
    changes: dict[str, Any] = {
        "status": status,
        "stage": chains.STAGE_EXPORTING,
        "plan_batch_id": batch_id,
    }
    if totals is not None:
        changes["totals"] = totals
    if export_batch_id is not None:
        changes["export_batch_id"] = export_batch_id
    return chains.update_state(conn, chain["id"], version, **changes)


def _exporter(
    conn: sqlite3.Connection,
    pid: str,
    plan_id: str,
    *,
    submit: int = 0,
    export_status: str = exports_repo.STATUS_PENDING,
    summary: dict[str, Any] | None = None,
    result_extra: dict[str, Any] | None = None,
    calls: list[dict[str, Any]] | None = None,
) -> Any:
    def _run(context: Any, project_id: str, batch_id: str, *, max_exports: int) -> dict[str, Any]:
        if calls is not None:
            calls.append({"batch_id": batch_id, "max_exports": max_exports})
        for _ in range(submit):
            _export(conn, pid, plan_id, status=export_status)
        base = {
            "candidates": 3,
            "submitted": submit,
            "deduped": 0,
            "skipped": 0,
            "rejected": 0,
            "failed_transient": 0,
            "failed_fatal": 0,
        }
        if summary:
            base.update(summary)
        result: dict[str, Any] = {"summary": base, "stop_reason": None}
        if result_extra:
            result.update(result_extra)
        return result

    return _run


def test_submitted_exports_update_totals_and_cursor(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-1"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(memory_db, pid, batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(memory_db, pid, plan_id, submit=2),
    )

    assert result.action == decide.STAY
    saved = chains.get(memory_db, chain["id"])
    assert saved["stage"] == chains.STAGE_EXPORTING
    assert saved["export_batch_id"] == batch
    assert saved["totals"]["submitted"] == 2
    assert saved["totals"]["used"] == 2
    assert saved["totals"]["failure_streak"] == 0


def test_chain_batch_override_flows_to_exporter(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    batch = "batch-override"
    plan_id = _plan(memory_db, pid, batch)
    created = chains.create(memory_db, pid, settings={"batch_exports": 2})
    chain = chains.update_state(
        memory_db,
        created["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_EXPORTING,
        plan_batch_id=batch,
    )
    calls: list[dict[str, Any]] = []

    loop.run_export_phase(
        ctx,
        chain,
        exporter=_exporter(memory_db, pid, plan_id, submit=1, calls=calls),
    )

    assert calls[0]["max_exports"] == 2


def test_consecutive_transient_failures_open_circuit(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-2"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(
        memory_db,
        pid,
        batch,
        totals={"failure_streak": 2},
        export_batch_id=batch,
    )

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "failed_transient": 1},
        ),
    )

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == job_errors.STOP_FAILURE_CIRCUIT
    assert saved["waiting"][0]["reason_code"] == job_errors.STOP_FAILURE_CIRCUIT
    assert saved["totals"]["failure_streak"] == 3


def test_fatal_stop_opens_immediately(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-fatal"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "failed_fatal": 1},
            result_extra={
                "stop_reason": job_errors.STOP_FATAL,
                "failures": [{"fatal": True, "error": "403 鉴权失败"}],
            },
        ),
    )

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["stop_reason"] == job_errors.STOP_FATAL
    assert "403" in saved["waiting"][0]["message"]


def test_project_cap_reached_without_active_waits_human(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
) -> None:
    policy = autopilot.AutopilotPolicy(True, 10, 2, 3)
    pid = _project(memory_db)
    batch = "batch-cap"
    plan_id = _plan(memory_db, pid, batch)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_COMPLETED)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_FAILED)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)
    calls: list[dict[str, Any]] = []

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(memory_db, pid, plan_id, calls=calls),
    )

    assert result.action == decide.WAIT_HUMAN
    assert calls == []
    saved = chains.get(memory_db, chain["id"])
    assert saved["stop_reason"] == loop.REASON_BUDGET_CAP
    # 预算帽是整批口径，不把某个历史方案误标成责任方案。
    assert "plan_id" not in saved["waiting"][0]


def test_project_cap_draining_with_active_stays(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
) -> None:
    policy = autopilot.AutopilotPolicy(True, 10, 2, 3)
    pid = _project(memory_db)
    batch = "batch-drain"
    plan_id = _plan(memory_db, pid, batch)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_COMPLETED)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_RUNNING)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(memory_db, pid, plan_id),
    )

    assert result.action == decide.STAY
    # 预算排空等待期间不写 chain，版本不变。
    assert chains.get(memory_db, chain["id"])["version"] == chain["version"]


def test_quality_hold_with_replan_budget_returns_to_planning(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-quality"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "rejected": 1},
            result_extra={
                "rejected": [
                    {
                        "plan_id": plan_id,
                        "reason_code": "quality_hold",
                        "reason": "方案质量未达到自动导出线",
                    }
                ]
            },
        ),
    )

    assert result.action == loop.OUTCOME_REPLAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_RUNNING
    assert saved["stage"] == chains.STAGE_PLANNING
    assert saved["plan_batch_id"] is None
    assert saved["totals"]["replan_rounds"] == 1
    assert saved["totals"]["pending_exclude_plan_ids"] == [plan_id]


def test_quality_replan_state_is_consumed_by_planning_reconciler(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-quality-handoff"
    plan_id = _plan(memory_db, pid, batch)
    episodes_repo.replace_all(
        memory_db,
        pid,
        [{"episode_number": 1, "source_path": "/media/a/1.mp4", "duration": 12.0}],
    )
    memory_db.execute("UPDATE episodes SET status = 'done' WHERE project_id = ?", (pid,))
    memory_db.commit()
    projects_repo.update_settings(
        memory_db,
        pid,
        {"last_plan_batch": {"modes": ["quick_cut"], "k": 1}},
    )
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    replanned = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "rejected": 1},
            result_extra={
                "rejected": [
                    {"plan_id": plan_id, "reason_code": "quality_hold", "reason": "未达标"}
                ]
            },
        ),
    )
    assert replanned.action == loop.OUTCOME_REPLAN

    job_store = jobs_mod.JobStore(memory_db)
    planning_ctx = SimpleNamespace(conn=memory_db, job_store=job_store)
    calls: list[dict[str, Any]] = []

    def starter(_context: Any, params: dict[str, Any]) -> dict[str, str]:
        calls.append(params)
        job_id = job_store.create("narration", ref_id=pid)
        return {"job_id": job_id, "batch_id": job_id}

    advanced = reconciler.advance_chain(
        planning_ctx, replanned.chain["id"], plan_starter=starter
    )

    assert advanced.action == decide.START_PLAN
    assert calls[0]["exclude_plan_ids"] == [plan_id]
    saved = chains.get(memory_db, replanned.chain["id"])
    assert saved["plan_batch_id"] == advanced.batch_id
    assert "pending_exclude_plan_ids" not in saved["totals"]


def test_quality_hold_after_replan_budget_waits_human(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-quality-exhausted"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(
        memory_db,
        pid,
        batch,
        export_batch_id=batch,
        totals={"replan_rounds": 1},
    )

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "rejected": 1},
            result_extra={
                "rejected": [
                    {
                        "plan_id": plan_id,
                        "reason_code": "quality_hold",
                        "reason": "重生成后仍未达标",
                    }
                ]
            },
        ),
    )

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == "quality_hold"
    assert saved["totals"]["replan_rounds"] == 1


def test_all_rejected_for_voice_waits_with_voice_code(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-voice"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "rejected": 3},
            result_extra={
                "rejected": [
                    {
                        "plan_id": plan_id,
                        "reason_code": export_api.REASON_VOICE_UNAVAILABLE,
                        "reason": "缺少可用配音音色",
                    }
                ]
            },
        ),
    )

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["waiting"][0]["reason_code"] == export_api.REASON_VOICE_UNAVAILABLE
    # 音色全拒能定位到责任方案：waiting 项带 plan_id，供前端深链回审查。
    assert saved["waiting"][0]["plan_id"] == plan_id


def test_candidates_exhausted_with_completed_exports_enters_rendering(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-done"
    plan_id = _plan(memory_db, pid, batch)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_COMPLETED)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "skipped": 3},
            result_extra={
                "skipped": [{"reason_code": "duplicate_overlap", "reason": "高度重叠"}]
            },
        ),
    )

    assert result.action == loop.OUTCOME_RENDERING
    saved = chains.get(memory_db, chain["id"])
    assert saved["stage"] == chains.STAGE_RENDERING


def test_idle_dedup_tick_does_not_bump_version(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-idle"
    plan_id = _plan(memory_db, pid, batch)
    _export(memory_db, pid, plan_id, status=exports_repo.STATUS_RUNNING)
    chain = _exporting_chain(memory_db, pid, batch, export_batch_id=batch)

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(
            memory_db,
            pid,
            plan_id,
            summary={"submitted": 0, "deduped": 1},
        ),
    )

    assert result.action == decide.STAY
    assert chains.get(memory_db, chain["id"])["version"] == chain["version"]


def test_human_held_chain_is_noop(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    policy: autopilot.AutopilotPolicy,
) -> None:
    pid = _project(memory_db)
    batch = "batch-paused"
    plan_id = _plan(memory_db, pid, batch)
    chain = _exporting_chain(
        memory_db,
        pid,
        batch,
        export_batch_id=batch,
        status=chains.STATUS_PAUSED,
    )
    calls: list[dict[str, Any]] = []

    result = loop.run_export_phase(
        ctx,
        chain,
        policy=policy,
        exporter=_exporter(memory_db, pid, plan_id, calls=calls),
    )

    assert result.action == decide.NOOP
    assert calls == []
