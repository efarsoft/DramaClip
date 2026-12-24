"""production_chains 仓储：创建/JSON 读写、项目唯一活跃占用、版本 CAS 与终态释放。"""

from __future__ import annotations

import sqlite3

import pytest

from dramaclip.flows import production_chain as lifecycle
from dramaclip.infra.storage.repos import production_chains as chains


def test_create_persists_json_snapshots_and_defaults(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chains.create(
        memory_db,
        "p1",
        trigger_source=chains.TRIGGER_IMPORT,
        settings={"batch_exports": 10},
        scope={"episode_ids": ["e1"]},
    )

    assert chain["status"] == chains.STATUS_ENROLLED
    assert chain["stage"] == ""
    assert chain["version"] == 0
    assert chain["trigger_source"] == "import"
    assert chain["settings"] == {"batch_exports": 10}
    assert chain["scope"] == {"episode_ids": ["e1"]}
    assert chain["totals"] == {}
    assert chain["waiting"] == []
    assert chain["plan_batch_id"] is None
    assert chain["finished_at"] is None

    fetched = chains.get(memory_db, chain["id"])
    assert fetched is not None and fetched["project_id"] == "p1"


def test_only_one_active_chain_per_project_and_terminal_releases_lock(
    memory_db: sqlite3.Connection,
) -> None:
    first = chains.create(memory_db, "p1")

    with pytest.raises(chains.ActiveChainExists) as exc:
        chains.create(memory_db, "p1")
    assert exc.value.active_chain_id == first["id"]

    # 不同项目互不阻塞。
    other = chains.create(memory_db, "p2")
    assert other["project_id"] == "p2"

    chains.update_state(
        memory_db,
        first["id"],
        first["version"],
        status=chains.STATUS_CANCELLED,
    )
    # 终态后允许为同一项目新开链（部分唯一索引只约束未终结行）。
    reopened = chains.create(memory_db, "p1")
    assert reopened["id"] != first["id"]
    assert chains.find_active_by_project(memory_db, "p1")["id"] == reopened["id"]


def test_paused_and_waiting_human_still_hold_project_lock(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chains.create(memory_db, "p1")
    running = chains.update_state(
        memory_db, chain["id"], 0, status=chains.STATUS_RUNNING
    )
    paused = chains.update_state(
        memory_db, running["id"], running["version"], status=chains.STATUS_PAUSED
    )

    assert chains.find_active_by_project(memory_db, "p1")["id"] == paused["id"]
    with pytest.raises(chains.ActiveChainExists):
        chains.create(memory_db, "p1")


def test_cas_version_conflict_does_not_overwrite(memory_db: sqlite3.Connection) -> None:
    chain = chains.create(memory_db, "p1")
    chains.update_state(memory_db, chain["id"], 0, status=chains.STATUS_RUNNING)

    with pytest.raises(chains.ChainVersionConflict):
        chains.update_state(
            memory_db, chain["id"], 0, status=chains.STATUS_PAUSED
        )

    current = chains.get(memory_db, chain["id"])
    assert current["status"] == chains.STATUS_RUNNING
    assert current["version"] == 1


def test_terminal_transition_sets_finished_at_and_persists_cursors(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chains.create(memory_db, "p1")
    running = chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_EXPORTING,
        plan_batch_id="batch-1",
        totals={"submitted": 3},
    )
    done = chains.update_state(
        memory_db,
        running["id"],
        running["version"],
        status=chains.STATUS_DONE,
        totals={"submitted": 3, "deduped": 1},
    )

    assert done["finished_at"] is not None
    assert done["stage"] == chains.STAGE_EXPORTING
    assert done["plan_batch_id"] == "batch-1"
    assert done["totals"] == {"submitted": 3, "deduped": 1}


def test_update_missing_chain_raises_not_found(memory_db: sqlite3.Connection) -> None:
    with pytest.raises(chains.ChainNotFound):
        chains.update_state(memory_db, "nope", 0, status=chains.STATUS_RUNNING)


def test_list_by_project_is_newest_first(memory_db: sqlite3.Connection) -> None:
    first = chains.create(memory_db, "p1")
    chains.update_state(
        memory_db, first["id"], 0, status=chains.STATUS_CANCELLED
    )
    second = chains.create(memory_db, "p1")

    rows = chains.list_by_project(memory_db, "p1")
    assert [row["id"] for row in rows] == [second["id"], first["id"]]


def test_lifecycle_transition_whitelist() -> None:
    ensure = lifecycle.ensure_transition

    ensure(chains.STATUS_ENROLLED, chains.STATUS_RUNNING)
    ensure(chains.STATUS_RUNNING, chains.STATUS_WAITING_HUMAN)
    ensure(chains.STATUS_WAITING_HUMAN, chains.STATUS_RUNNING)
    ensure(chains.STATUS_PAUSED, chains.STATUS_RUNNING)
    ensure(chains.STATUS_RUNNING, chains.STATUS_DONE)
    # 同状态幂等。
    ensure(chains.STATUS_RUNNING, chains.STATUS_RUNNING)

    for terminal in chains.TERMINAL_STATUSES:
        assert lifecycle.can_transition(terminal, chains.STATUS_RUNNING) is False

    with pytest.raises(lifecycle.InvalidTransition):
        lifecycle.ensure_transition(chains.STATUS_DONE, chains.STATUS_RUNNING)
    with pytest.raises(lifecycle.InvalidTransition):
        lifecycle.ensure_transition(chains.STATUS_PAUSED, chains.STATUS_DONE)


def test_list_runnable_only_enrolled_and_running_oldest_first(
    memory_db: sqlite3.Connection,
) -> None:
    enrolled = chains.create(memory_db, "p1")
    running = chains.create(memory_db, "p2")
    chains.update_state(
        memory_db,
        running["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_ANALYZING,
    )
    paused = chains.create(memory_db, "p3")
    chains.update_state(memory_db, paused["id"], 0, status=chains.STATUS_PAUSED)
    waiting = chains.create(memory_db, "p4")
    chains.update_state(
        memory_db, waiting["id"], 0, status=chains.STATUS_WAITING_HUMAN
    )
    cancelled = chains.create(memory_db, "p5")
    chains.update_state(
        memory_db, cancelled["id"], 0, status=chains.STATUS_CANCELLED
    )

    rows = chains.list_runnable(memory_db)
    assert [row["id"] for row in rows] == [enrolled["id"], running["id"]]

    assert [row["id"] for row in chains.list_runnable(memory_db, limit=1)] == [
        enrolled["id"]
    ]

