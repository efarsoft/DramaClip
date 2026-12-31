"""rendering 终态守望：在途等待、成片完成、部分失败、全失败分类与批次隔离。"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from dramaclip.api import chain_render_watch as watch
from dramaclip.flows.autopilot import AutopilotPolicy
from dramaclip.flows.job_errors import STOP_FAILURE_CIRCUIT, STOP_FATAL
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo

BATCH = "batch-1"
POLICY = AutopilotPolicy(
    enabled=True, batch_exports=10, project_export_cap=100, failure_limit=3
)


@pytest.fixture
def project(memory_db: sqlite3.Connection) -> str:
    return projects_repo.create(memory_db, "剧 A", "D:/shows/a")["id"]


def _plan(db: sqlite3.Connection, pid: str, batch_id: str = BATCH) -> dict:
    return plans_repo.create(
        db, pid, "quick_cut", ["e1"], {"clips": []}, batch_id=batch_id
    )


def _export(
    db: sqlite3.Connection,
    pid: str,
    plan_id: str,
    *,
    status: str,
    error: str | None = None,
) -> str:
    eid = exports_repo.create(db, pid, plan_id, "quick_cut")
    if status == exports_repo.STATUS_COMPLETED:
        exports_repo.mark_completed(db, eid, f"D:/out/{eid}.mp4")
    elif status == exports_repo.STATUS_FAILED:
        exports_repo.mark_failed(db, eid, error or "渲染失败")
    elif status == exports_repo.STATUS_RUNNING:
        exports_repo.mark_running(db, eid)
    elif status == exports_repo.STATUS_CANCELLED:
        exports_repo.mark_cancelled(db, eid)
    return eid


def _rendering_chain(
    db: sqlite3.Connection, pid: str, batch_id: str = BATCH
) -> dict:
    chain = chains.create(db, pid)
    return chains.update_state(
        db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_RENDERING,
        plan_batch_id=batch_id,
        export_batch_id=batch_id,
    )


def _context(db: sqlite3.Connection):
    return SimpleNamespace(conn=db, settings={}, notifier=None)


def _set_selfcheck(db: sqlite3.Connection, export_id: str, state: str, payload: dict) -> None:
    exports_repo.set_selfcheck(db, export_id, json.dumps(payload), state)


def test_failed_selfcheck_replans_with_remaining_budget(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    eid = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(
        memory_db,
        eid,
        "failed",
        {"ending": {"pass": False, "reason": "mid_line"}, "avsync": {"pass": True}},
    )
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_REPLAN
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_RUNNING
    assert fresh["stage"] == chains.STAGE_PLANNING
    assert fresh["plan_batch_id"] is None
    assert fresh["export_batch_id"] is None
    totals = fresh["totals"]
    assert totals["selfcheck_failed"] == 1
    assert totals["rendered_completed"] == 1
    assert totals[watch.REPLAN_ROUNDS_KEY] == 1
    assert totals[watch.PENDING_EXCLUDE_PLAN_IDS_KEY] == [plan["id"]]
    assert totals[watch.LAST_REPLAN_REASON_KEY] == watch.REPLAN_REASON_SELFCHECK


def test_failed_selfcheck_waits_human_after_replan_budget_exhausted(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    eid = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(
        memory_db,
        eid,
        "failed",
        {"ending": {"pass": False, "reason": "mid_line"}, "avsync": {"pass": True}},
    )
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={watch.REPLAN_ROUNDS_KEY: 1},
    )
    chain = chains.get(memory_db, chain["id"])

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == "wait_human"
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == watch.REASON_SELFCHECK_FAILED
    assert fresh["waiting"][0]["reason_code"] == watch.REASON_SELFCHECK_FAILED
    assert "结尾切在句中" in fresh["waiting"][0]["message"]
    assert "已自动重新生成 1 轮，成片自检仍未达标：" in fresh["waiting"][0]["message"]
    assert fresh["totals"]["selfcheck_failed"] == 1
    assert fresh["totals"]["rendered_completed"] == 1


def test_selfcheck_failed_with_passing_sibling_delivers_good_film(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    good = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, good, "passed", {"duration": {"pass": True}})
    red = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, red, "failed", {"caption_placement": {"pass": False}})
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    totals = fresh["totals"]
    assert totals["selfcheck_failed"] == 1
    assert totals["selfcheck_failed_export_ids"] == [red]
    assert totals["rendered_completed"] == 2
    assert "字幕被盖" in (result.detail or "")
    assert "不自动交付" in (result.detail or "")


def test_partial_red_archives_only_passing_sibling(
    memory_db: sqlite3.Connection,
    project: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.api import publish_archive

    plan = _plan(memory_db, project)
    good = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, good, "passed", {"duration": {"pass": True}})
    red = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, red, "failed", {"caption_placement": {"pass": False}})
    chain = _rendering_chain(memory_db, project)
    archived_rows: list[list[str]] = []

    def fake_archive_rows(_context, rows, **_kwargs):
        ids = [str(row["id"]) for row in rows]
        archived_rows.append(ids)
        return ids

    monkeypatch.setattr(publish_archive, "archive_rows", fake_archive_rows)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert archived_rows == [[good]]


def test_selfcheck_ack_allows_failed_pack_archive_after_human_review(
    memory_db: sqlite3.Connection,
    project: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.api import publish_archive

    plan = _plan(memory_db, project)
    eid = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, eid, "failed", {"ending": {"pass": False}})
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={watch.SELFCHECK_ACK_KEY: True},
    )
    fresh = chains.get(memory_db, chain["id"])
    archive_kwargs: list[dict] = []

    def fake_archive_rows(_context, rows, **kwargs):
        archive_kwargs.append(kwargs)
        return [str(row["id"]) for row in rows]

    monkeypatch.setattr(publish_archive, "archive_rows", fake_archive_rows)

    result = watch.run_render_phase(_context(memory_db), fresh, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    assert archive_kwargs == [{"include_failed": True}]


def test_selfcheck_ack_allows_settlement_after_human_review(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    eid = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, eid, "failed", {"ending": {"pass": False}})
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={watch.SELFCHECK_ACK_KEY: True},
    )
    fresh = chains.get(memory_db, chain["id"])

    result = watch.run_render_phase(_context(memory_db), fresh, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE


def test_active_render_stays_without_version_bump(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_RUNNING)
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == "stay"
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_RUNNING
    assert fresh["version"] == chain["version"]


def test_done_settlement_archives_publish_pack_next_to_film(
    memory_db: sqlite3.Connection, project: str, tmp_path
) -> None:
    plan = _plan(memory_db, project)
    plans_repo.set_titles(
        memory_db,
        plan["id"],
        json.dumps([{"text": "她转身那一刻", "selected": True}], ensure_ascii=False),
    )
    plans_repo.set_publish_meta(
        memory_db, plan["id"], json.dumps({"caption": "钩子", "tags": ["逆袭"]})
    )
    eid = exports_repo.create(memory_db, project, plan["id"], "quick_cut")
    film = tmp_path / "film.mp4"
    exports_repo.mark_completed(memory_db, eid, str(film))
    _set_selfcheck(memory_db, eid, "passed", {"duration": {"pass": True}})
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    archive = film.with_suffix(".publish.json")
    assert archive.is_file()
    payload = json.loads(archive.read_text(encoding="utf-8"))
    assert payload["export_id"] == eid
    assert payload["title"] == "她转身那一刻"
    assert payload["platforms"]["抖音"]["tags"]
    assert len(payload["checklist"]) == 5
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["totals"]["publish_packs_archived"] == [eid]


def test_publish_pack_archive_failure_does_not_block_delivery(
    memory_db: sqlite3.Connection, project: str, tmp_path
) -> None:
    plan = _plan(memory_db, project)
    eid = exports_repo.create(memory_db, project, plan["id"], "quick_cut")
    exports_repo.mark_completed(
        memory_db, eid, str(tmp_path / "no_such_dir" / "film.mp4")
    )
    _set_selfcheck(memory_db, eid, "passed", {"duration": {"pass": True}})
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    assert "publish_packs_archived" not in fresh["totals"]


def test_passing_batch_clears_stale_selfcheck_counters(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    good = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _set_selfcheck(memory_db, good, "passed", {"duration": {"pass": True}})
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={"selfcheck_failed": 1, "selfcheck_failed_export_ids": ["old"]},
    )
    chain = chains.get(memory_db, chain["id"])

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert "selfcheck_failed" not in fresh["totals"]
    assert "selfcheck_failed_export_ids" not in fresh["totals"]


def test_completed_exports_finish_chain(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    assert fresh["finished_at"] is not None
    assert fresh["totals"]["rendered_completed"] == 1
    assert fresh["totals"]["render_failed"] == 0


def test_partial_failure_with_output_still_done_but_recorded(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="合成超时",
    )
    chain = _rendering_chain(memory_db, project)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    assert fresh["totals"]["rendered_completed"] == 1
    assert fresh["totals"]["render_failed"] == 1
    assert fresh["totals"]["render_errors"][0]["error"] == "合成超时"


def test_partial_failure_auto_retries_before_done(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    failed_id = _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="合成超时",
    )
    calls: list[str] = []

    def fake_retry(context, params):
        calls.append(str(params["export_id"]))
        return {"job_id": "j1", "export_id": params["export_id"]}

    monkeypatch.setattr(export_api, "retry", fake_retry)
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_RETRY
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_RUNNING
    assert fresh["stage"] == chains.STAGE_RENDERING
    assert fresh["totals"][watch.RENDER_RETRY_ROUNDS_KEY] == 1
    assert fresh["totals"][watch.RENDER_RETRY_IDS_KEY] == [failed_id]
    assert calls == [failed_id]


def test_partial_failure_finishes_done_after_retry_budget(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="合成超时",
    )
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={watch.RENDER_RETRY_ROUNDS_KEY: 1},
    )
    chain = chains.get(memory_db, chain["id"])

    def fail_if_called(context, params):
        raise AssertionError("预算耗尽后不应再自动重试")

    monkeypatch.setattr(export_api, "retry", fail_if_called)
    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    assert fresh["totals"]["render_failed"] == 1
    assert "已自动重试 1 轮" in (result.detail or "")


def test_partial_failure_with_fatal_error_skips_auto_retry(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="401 Unauthorized: invalid api key",
    )
    chain = _rendering_chain(memory_db, project)

    def fail_if_called(context, params):
        raise AssertionError("致命错误不应自动重试")

    monkeypatch.setattr(export_api, "retry", fail_if_called)
    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_DONE
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_DONE
    assert fresh["totals"]["render_failed"] == 1


def test_all_failed_below_threshold_waits_with_render_code(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_FAILED)
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == "wait_human"
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == watch.REASON_RENDER_FAILED
    assert fresh["waiting"][0]["reason_code"] == watch.REASON_RENDER_FAILED
    assert fresh["waiting"][0]["plan_id"] == plan["id"]


def test_failed_render_auto_retries_within_budget(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    eid = _export(memory_db, project, plan["id"], status=exports_repo.STATUS_FAILED)
    calls: list[str] = []

    def fake_retry(context, params):
        calls.append(str(params["export_id"]))
        return {"job_id": "j1", "export_id": params["export_id"]}

    monkeypatch.setattr(export_api, "retry", fake_retry)
    chain = _rendering_chain(memory_db, project)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == watch.OUTCOME_RETRY
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_RUNNING
    assert fresh["stage"] == chains.STAGE_RENDERING
    assert fresh["totals"][watch.RENDER_RETRY_ROUNDS_KEY] == 1
    assert fresh["totals"][watch.RENDER_RETRY_IDS_KEY] == [eid]
    assert calls == [eid]


def test_failed_render_stops_retrying_after_budget(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_FAILED)
    chain = _rendering_chain(memory_db, project)
    chains.update_state(
        memory_db,
        chain["id"],
        chain["version"],
        totals={watch.RENDER_RETRY_ROUNDS_KEY: 1},
    )
    chain = chains.get(memory_db, chain["id"])

    def fail_if_called(context, params):
        raise AssertionError("预算耗尽后不应再自动重试")

    monkeypatch.setattr(export_api, "retry", fail_if_called)

    result = watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    assert result.action == "wait_human"
    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == watch.REASON_RENDER_FAILED
    assert fresh["waiting"][0]["plan_id"] == plan["id"]
    assert "已自动重试 1 轮" in fresh["waiting"][0]["message"]


def test_fatal_render_error_skips_auto_retry(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="401 Unauthorized: invalid api key",
    )
    chain = _rendering_chain(memory_db, project)

    def fail_if_called(context, params):
        raise AssertionError("致命错误不应自动重试")

    monkeypatch.setattr(export_api, "retry", fail_if_called)
    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["stop_reason"] == STOP_FATAL


def test_render_retry_skipped_when_retry_rejected(
    memory_db: sqlite3.Connection, project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.api import export as export_api

    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_FAILED)
    chain = _rendering_chain(memory_db, project)

    def reject(context, params):
        raise RuntimeError("守卫拒绝")

    monkeypatch.setattr(export_api, "retry", reject)
    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == watch.REASON_RENDER_FAILED
    assert watch.RENDER_RETRY_ROUNDS_KEY not in fresh["totals"]


def test_fatal_render_error_waits_immediately(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(
        memory_db,
        project,
        plan["id"],
        status=exports_repo.STATUS_FAILED,
        error="401 Unauthorized: invalid api key",
    )
    chain = _rendering_chain(memory_db, project)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == STOP_FATAL
    assert "plan_id" not in fresh["waiting"][0]


def test_repeated_render_failures_hit_circuit(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    for _ in range(3):
        _export(memory_db, project, plan["id"], status=exports_repo.STATUS_FAILED)
    chain = _rendering_chain(memory_db, project)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["stop_reason"] == STOP_FAILURE_CIRCUIT
    assert "plan_id" not in fresh["waiting"][0]


def test_all_cancelled_waits(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_CANCELLED)
    chain = _rendering_chain(memory_db, project)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["status"] == chains.STATUS_WAITING_HUMAN
    assert fresh["stop_reason"] == watch.REASON_RENDER_CANCELLED


def test_no_exports_waits_empty(
    memory_db: sqlite3.Connection, project: str
) -> None:
    chain = _rendering_chain(memory_db, project)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["stop_reason"] == watch.REASON_RENDER_EMPTY


def test_other_batch_exports_not_counted(
    memory_db: sqlite3.Connection, project: str
) -> None:
    other = _plan(memory_db, project, batch_id="batch-other")
    _export(memory_db, project, other["id"], status=exports_repo.STATUS_COMPLETED)
    chain = _rendering_chain(memory_db, project, batch_id=BATCH)

    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)

    fresh = chains.get(memory_db, chain["id"])
    assert fresh["stop_reason"] == watch.REASON_RENDER_EMPTY


def test_terminal_chain_is_noop(
    memory_db: sqlite3.Connection, project: str
) -> None:
    plan = _plan(memory_db, project)
    _export(memory_db, project, plan["id"], status=exports_repo.STATUS_COMPLETED)
    chain = _rendering_chain(memory_db, project)
    watch.run_render_phase(_context(memory_db), chain, policy=POLICY)
    done = chains.get(memory_db, chain["id"])

    result = watch.run_render_phase(_context(memory_db), done, policy=POLICY)
    assert result.action == "noop"
