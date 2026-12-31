"""chain_reconciler 执行器：真实内存库/作业表上的推进、幂等与崩溃窗口。

不接真实 LLM：plan_starter 用可控假函数模拟 plan_variants 的建作业与返回；规划方案、
集状态、链版本全部走生产仓储，断言的是提交后的持久状态而不仅是调用次数。
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import chain_reconciler as rec
from dramaclip.flows import chain_reconcile as decide
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo


@pytest.fixture
def job_store(memory_db: sqlite3.Connection) -> jobs_mod.JobStore:
    return jobs_mod.JobStore(memory_db)


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, job_store: jobs_mod.JobStore) -> SimpleNamespace:
    # asr_blocker 由各用例显式注入，避免依赖 settings/data_dir 与真实模型目录。
    return SimpleNamespace(conn=memory_db, job_store=job_store)


def _project(conn: sqlite3.Connection) -> str:
    return projects_repo.create(conn, "剧 A", "/media/a")["id"]


def _done_episodes(conn: sqlite3.Connection, project_id: str, count: int) -> list[str]:
    episodes_repo.replace_all(
        conn,
        project_id,
        [
            {
                "episode_number": index + 1,
                "source_path": f"/media/a/{index + 1}.mp4",
                "duration": 12.0,
            }
            for index in range(count)
        ],
    )
    conn.execute(
        "UPDATE episodes SET status = 'done' WHERE project_id = ?", (project_id,)
    )
    conn.commit()
    return [str(item["id"]) for item in episodes_repo.list_by_project(conn, project_id)]


def _seed_modes(conn: sqlite3.Connection, project_id: str, **batch_overrides: Any) -> None:
    batch = {"modes": ["quick_cut"], "k": 2, "promo_tasks": [], "raw_options": {}}
    batch.update(batch_overrides)
    projects_repo.update_settings(
        conn, project_id, {"last_plan_batch": batch}
    )


def _start_chain(
    conn: sqlite3.Connection, project_id: str, **kwargs: Any
) -> dict[str, Any]:
    return chains.create(conn, project_id, **kwargs)


def _fake_starter(
    job_store: jobs_mod.JobStore,
    project_id: str,
    calls: list[dict[str, Any]],
    *,
    on_submit: Any = None,
    fail: Exception | None = None,
) -> Any:
    def starter(context: Any, params: dict[str, Any]) -> dict[str, Any]:
        calls.append(params)
        if on_submit is not None:
            on_submit(context, params)
        if fail is not None:
            raise fail
        job_id = job_store.create("narration", ref_id=project_id)
        return {"job_id": job_id, "batch_id": job_id}

    return starter


def test_first_tick_starts_planning_and_persists_batch_once(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 3)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.START_PLAN
    assert len(calls) == 1
    assert calls[0]["modes"] == ["quick_cut"]
    assert calls[0]["k"] == 2
    # 不限取材范围时不传 episode_ids，由规划入口取全部已完成集。
    assert "episode_ids" not in calls[0]

    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_RUNNING
    assert saved["stage"] == chains.STAGE_PLANNING
    assert saved["plan_batch_id"] == result.batch_id
    assert saved["version"] == 2

    # 作业仍活跃：再次对账只 STAY，不重复发起规划、不递增版本。
    again = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )
    assert again.action == decide.STAY
    assert len(calls) == 1
    assert chains.get(memory_db, chain["id"])["version"] == 2


def test_start_planning_adopts_high_character_suggestions_before_starter(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    ctx.settings = {"analysis.auto_naming": "1"}
    pid = _project(memory_db)
    episode_id = _done_episodes(memory_db, pid, 1)[0]
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    suggestions_repo.replace_pending(
        memory_db,
        pid,
        [
            {
                "episode_id": episode_id,
                "episode_number": 1,
                "speaker_key": "1|S01",
                "label": "S01",
                "name": "陈岩",
                "confidence": "high",
                "score": 3,
                "source": "llm",
            }
        ],
    )
    observed: list[str | None] = []

    def _on_submit(context: SimpleNamespace, _params: dict[str, Any]) -> None:
        raw = projects_repo.get_settings(context.conn, pid).get("speaker.mapping")
        mapping = json.loads(raw or "{}")
        observed.append(mapping.get("1|S01"))

    result = rec.advance_chain(
        ctx,
        chain["id"],
        plan_starter=_fake_starter(job_store, pid, [], on_submit=_on_submit),
    )

    assert result.action == decide.START_PLAN
    assert observed == ["陈岩"]
    row = suggestions_repo.get(memory_db, pid, "1|S01")
    assert row is not None and row["status"] == suggestions_repo.ADOPTED


def test_character_settlement_failure_does_not_block_planning(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx.settings = {"analysis.auto_naming": "1"}
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 1)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    import dramaclip.flows.character_resolve_flow as character_flow

    def _boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("mapping db locked")

    monkeypatch.setattr(character_flow, "adopt_auto_candidates", _boom)

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.START_PLAN
    assert len(calls) == 1


def test_character_settlement_switch_disabled_skips_adoption(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx.settings = {"analysis.auto_naming": "0"}
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 1)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    import dramaclip.flows.character_resolve_flow as character_flow

    def _unexpected(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("关闭自动命名时不应结算人物建议")

    monkeypatch.setattr(character_flow, "adopt_auto_candidates", _unexpected)

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.START_PLAN
    assert len(calls) == 1


def test_pending_replan_excludes_failed_plans_and_clears_marker(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 1)
    _seed_modes(memory_db, pid)
    created = _start_chain(memory_db, pid)
    chain = chains.update_state(
        memory_db,
        created["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
        totals={
            "replan_rounds": 1,
            "pending_exclude_plan_ids": ["old-plan-1", "old-plan-2"],
        },
    )
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.START_PLAN
    assert calls[0]["exclude_plan_ids"] == ["old-plan-1", "old-plan-2"]
    saved = chains.get(memory_db, chain["id"])
    assert saved["plan_batch_id"] == result.batch_id
    assert "pending_exclude_plan_ids" not in saved["totals"]
    assert saved["totals"]["replan_rounds"] == 1


def test_scope_episode_limit_takes_ordered_head(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    done_ids = _done_episodes(memory_db, pid, 4)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid, scope={"episode_limit": 2})
    calls: list[dict[str, Any]] = []

    rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert calls[0]["episode_ids"] == done_ids[:2]


def test_missing_modes_waits_human_without_creating_job(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.WAIT_HUMAN
    assert calls == []
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stage"] == chains.STAGE_PLANNING
    assert saved["stop_reason"] == decide.REASON_PLAN_DEFAULTS_MISSING
    assert saved["waiting"][0]["reason_code"] == decide.REASON_PLAN_DEFAULTS_MISSING


def test_active_narration_without_cursor_is_claimed_not_restarted(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    orphan_job = job_store.create("narration", ref_id=pid)
    job_store.mark_running(orphan_job)
    # 链已在 planning 但游标丢失（发起响应丢失/写游标前崩溃）。
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
    )
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.CLAIM_PLAN
    assert result.batch_id == orphan_job
    assert calls == []
    saved = chains.get(memory_db, chain["id"])
    assert saved["plan_batch_id"] == orphan_job
    assert saved["version"] == 2


def test_active_ingest_moves_enrolled_to_analyzing_and_stays(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    chain = _start_chain(memory_db, pid)
    ingest = job_store.create("analysis", ref_id=pid)
    job_store.mark_running(ingest)
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.STAY
    assert calls == []
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_RUNNING
    assert saved["stage"] == chains.STAGE_ANALYZING

    # 活动作业仍在：重复 tick 不产生新版本。
    rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )
    assert chains.get(memory_db, chain["id"])["version"] == saved["version"]


def test_zero_done_with_asr_blocker_waits_from_enrolled(
    ctx: SimpleNamespace, memory_db: sqlite3.Connection
) -> None:
    pid = _project(memory_db)
    chain = _start_chain(memory_db, pid)

    result = rec.advance_chain(
        ctx, chain["id"], asr_blocker=lambda _context: "缺少 ASR 模型"
    )

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stage"] == chains.STAGE_ANALYZING
    assert saved["stop_reason"] == decide.REASON_ASR_UNAVAILABLE
    assert "ASR" in saved["waiting"][0]["message"]

def test_failed_plan_batch_without_candidates_waits_after_budget(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    batch = job_store.create("narration", ref_id=pid)
    job_store.mark_failed(batch, "规划失败")
    chain = _start_chain(memory_db, pid)
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
        plan_batch_id=batch,
        totals={decide.PLAN_RETRY_ROUNDS_KEY: decide.PLAN_RETRY_BUDGET},
    )

    result = rec.advance_chain(ctx, chain["id"])

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == decide.REASON_PLAN_FAILED


def test_failed_plan_batch_retries_once_then_waits(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    batch = job_store.create("narration", ref_id=pid)
    job_store.mark_failed(batch, "LLM 网关超时")
    chain = _start_chain(memory_db, pid)
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
        plan_batch_id=batch,
    )
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.RETRY_PLAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_RUNNING
    assert saved["stage"] == chains.STAGE_PLANNING
    assert saved["plan_batch_id"] is None
    assert saved["totals"][decide.PLAN_RETRY_ROUNDS_KEY] == 1
    assert calls == []

    retried = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )
    assert retried.action == decide.START_PLAN
    assert len(calls) == 1
    assert retried.batch_id is not None
    assert retried.batch_id != batch

    job_store.mark_failed(retried.batch_id, "网关再次超时")
    exhausted = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )
    assert exhausted.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == decide.REASON_PLAN_FAILED
    assert len(calls) == 1


def test_failed_plan_batch_with_fatal_error_waits_immediately(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    batch = job_store.create("narration", ref_id=pid)
    job_store.mark_failed(batch, "401 鉴权失败")
    chain = _start_chain(memory_db, pid)
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
        plan_batch_id=batch,
    )

    result = rec.advance_chain(ctx, chain["id"])

    assert result.action == decide.WAIT_HUMAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == decide.REASON_PLAN_FAILED
    assert decide.PLAN_RETRY_ROUNDS_KEY not in saved["totals"]


def test_terminal_plan_with_candidates_enters_exporting_once(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    done_ids = _done_episodes(memory_db, pid, 2)
    batch = job_store.create("narration", ref_id=pid)
    job_store.mark_completed(batch)
    plans_repo.create(
        memory_db,
        pid,
        "quick_cut",
        done_ids,
        {"hook": "开场"},
        batch_id=batch,
    )
    chain = _start_chain(memory_db, pid)
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
        plan_batch_id=batch,
    )

    result = rec.advance_chain(ctx, chain["id"])
    assert result.action == decide.ENTER_EXPORTING
    saved = chains.get(memory_db, chain["id"])
    assert saved["stage"] == chains.STAGE_EXPORTING
    version_after_enter = saved["version"]

    # exporting 阶段的导出循环尚未在本执行器接入；决策层只给 STAY，不回退阶段。
    again = rec.advance_chain(ctx, chain["id"])
    assert again.action == decide.STAY
    assert chains.get(memory_db, chain["id"])["version"] == version_after_enter


def test_starter_error_retries_once_then_waits(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []
    failing = _fake_starter(
        job_store, pid, calls, fail=ValueError("模式暂未支持: x")
    )

    first = rec.advance_chain(ctx, chain["id"], plan_starter=failing)

    assert first.action == decide.RETRY_PLAN
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_RUNNING
    assert saved["stage"] == chains.STAGE_PLANNING
    assert saved["plan_batch_id"] is None
    assert saved["totals"][decide.PLAN_RETRY_ROUNDS_KEY] == 1
    assert len(calls) == 1

    result = rec.advance_chain(ctx, chain["id"], plan_starter=failing)

    assert result.action == rec.OUTCOME_PLAN_ERROR
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == decide.REASON_PLAN_START_FAILED
    assert "模式暂未支持" in saved["waiting"][0]["message"]
    assert saved["plan_batch_id"] is None
    assert len(calls) == 2


def test_starter_fatal_error_skips_retry(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx,
        chain["id"],
        plan_starter=_fake_starter(
            job_store, pid, calls, fail=RuntimeError("磁盘空间不足")
        ),
    )

    assert result.action == rec.OUTCOME_PLAN_ERROR
    saved = chains.get(memory_db, chain["id"])
    assert saved["status"] == chains.STATUS_WAITING_HUMAN
    assert saved["stop_reason"] == decide.REASON_PLAN_START_FAILED
    assert decide.PLAN_RETRY_ROUNDS_KEY not in saved["totals"]


def test_paused_chain_is_not_advanced(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    chains.update_state(memory_db, chain["id"], 0, status=chains.STATUS_PAUSED)
    calls: list[dict[str, Any]] = []

    result = rec.advance_chain(
        ctx, chain["id"], plan_starter=_fake_starter(job_store, pid, calls)
    )

    assert result.action == decide.NOOP
    assert calls == []
    assert chains.get(memory_db, chain["id"])["version"] == 1


def test_batch_cursor_cas_conflict_after_submit_is_backfilled(
    ctx: SimpleNamespace,
    memory_db: sqlite3.Connection,
    job_store: jobs_mod.JobStore,
) -> None:
    """规划作业已提交、回写游标前用户暂停：用新版本补记 batch，不丢计费作业。"""
    pid = _project(memory_db)
    _done_episodes(memory_db, pid, 2)
    _seed_modes(memory_db, pid)
    chain = _start_chain(memory_db, pid)
    calls: list[dict[str, Any]] = []

    def pause_during_submit(_context: Any, _params: dict[str, Any]) -> None:
        current = chains.get(memory_db, chain["id"])
        chains.update_state(
            memory_db, current["id"], current["version"], status=chains.STATUS_PAUSED
        )

    result = rec.advance_chain(
        ctx,
        chain["id"],
        plan_starter=_fake_starter(
            job_store, pid, calls, on_submit=pause_during_submit
        ),
    )

    assert result.batch_id is not None
    saved = chains.get(memory_db, chain["id"])
    # 尊重暂停状态，但游标已保留；用户 resume 后直接认领该批而非重建。
    assert saved["status"] == chains.STATUS_PAUSED
    assert saved["plan_batch_id"] == result.batch_id
    assert len(calls) == 1
