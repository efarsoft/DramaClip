"""后台对账 daemon：开关、按阶段分派、异常隔离、同链锁与线程启停。

执行器自身的状态推进由 chain_reconciler / chain_export_loop 的测试覆盖；这里只验证
调度层从库里捞链、分派、隔离故障与可停止，不重复构造规划/导出业务数据。
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from dramaclip.api import chain_daemon as daemon_mod
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import settings as settings_repo

ENABLED = {"autopilot.enabled_global": "true"}


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {"advance": [], "export": [], "render": []}

    def fake_advance(context, chain_id, **kwargs):  # noqa: ANN001
        calls["advance"].append(chain_id)

    def fake_export(context, chain, **kwargs):  # noqa: ANN001
        calls["export"].append(chain["id"])

    def fake_render(context, chain, **kwargs):  # noqa: ANN001
        calls["render"].append(chain["id"])

    monkeypatch.setattr(
        daemon_mod.chain_reconciler, "advance_chain", fake_advance
    )
    monkeypatch.setattr(
        daemon_mod.chain_export_loop, "run_export_phase", fake_export
    )
    monkeypatch.setattr(
        daemon_mod.chain_render_watch, "run_render_phase", fake_render
    )
    return calls


def _context(db: sqlite3.Connection, settings: dict | None = None):
    return SimpleNamespace(
        conn=db, settings=ENABLED if settings is None else settings
    )


def test_no_runnable_chain_scans_nothing(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db, {}))

    assert daemon.tick_once() == 0
    assert dispatched == {"advance": [], "export": [], "render": []}


def test_manual_chain_advances_even_when_auto_enroll_disabled(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    # enabled_global 缺省为 false：它只负责扫集后自动建链，不阻挡已显式创建的链。
    chain = chains.create(memory_db, "p1", trigger_source=chains.TRIGGER_MANUAL)
    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db, {}))

    assert daemon.tick_once() == 1
    assert dispatched["advance"] == [chain["id"]]


def test_global_pause_skips_all_dispatch(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    chain = chains.create(memory_db, "p1")
    chains.update_state(
        memory_db, chain["id"], 0, status=chains.STATUS_RUNNING,
        stage=chains.STAGE_EXPORTING,
    )
    settings_repo.set_value(memory_db, "autopilot.global_pause", "true")

    handled = daemon_mod.ChainReconcileDaemon(_context(memory_db)).tick_once()

    assert handled == 0
    assert dispatched == {"advance": [], "export": [], "render": []}
    # 暂停只门控调度，不篡改链状态，恢复后仍从原阶段续跑。
    after = chains.get(memory_db, chain["id"])
    assert after["status"] == chains.STATUS_RUNNING
    assert after["stage"] == chains.STAGE_EXPORTING


def test_global_pause_is_read_live_and_resumes_without_restart(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    chain = chains.create(memory_db, "p1")
    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db))

    settings_repo.set_value(memory_db, "autopilot.global_pause", "1")
    assert daemon.tick_once() == 0
    assert dispatched["advance"] == []

    settings_repo.set_value(memory_db, "autopilot.global_pause", "false")
    assert daemon.tick_once() == 1
    assert dispatched["advance"] == [chain["id"]]


def test_waiting_transition_emits_chain_event(
    memory_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = chains.create(memory_db, "p1")

    def go_waiting(context, chain_id, **kwargs):  # noqa: ANN001
        chains.update_state(
            memory_db, chain_id, 0, status=chains.STATUS_WAITING_HUMAN
        )

    monkeypatch.setattr(daemon_mod.chain_reconciler, "advance_chain", go_waiting)
    events: list[dict] = []
    context = _context(memory_db, {})
    context.notifier = SimpleNamespace(production_chain_changed=events.append)

    daemon_mod.ChainReconcileDaemon(context).tick_once()

    assert len(events) == 1
    assert events[0]["id"] == chain["id"]
    assert events[0]["status"] == chains.STATUS_WAITING_HUMAN


def test_active_transition_does_not_emit_chain_event(
    memory_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    chains.create(memory_db, "p1")

    def go_running(context, chain_id, **kwargs):  # noqa: ANN001
        chains.update_state(memory_db, chain_id, 0, status=chains.STATUS_RUNNING)

    monkeypatch.setattr(daemon_mod.chain_reconciler, "advance_chain", go_running)
    events: list[dict] = []
    context = _context(memory_db, {})
    context.notifier = SimpleNamespace(production_chain_changed=events.append)

    daemon_mod.ChainReconcileDaemon(context).tick_once()

    assert events == []


def test_settled_transition_without_notifier_does_not_raise(
    memory_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    chains.create(memory_db, "p1")

    def go_waiting(context, chain_id, **kwargs):  # noqa: ANN001
        chains.update_state(
            memory_db, chain_id, 0, status=chains.STATUS_WAITING_HUMAN
        )

    monkeypatch.setattr(daemon_mod.chain_reconciler, "advance_chain", go_waiting)

    assert daemon_mod.ChainReconcileDaemon(_context(memory_db, {})).tick_once() == 1


def test_dispatch_by_stage_and_skip_human_states(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    enrolled = chains.create(memory_db, "p1")  # 空 stage 按 analyzing
    planning = chains.create(memory_db, "p2")
    chains.update_state(
        memory_db,
        planning["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_PLANNING,
    )
    exporting = chains.create(memory_db, "p3")
    chains.update_state(
        memory_db,
        exporting["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_EXPORTING,
    )
    rendering = chains.create(memory_db, "p5")
    chains.update_state(
        memory_db,
        rendering["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_RENDERING,
    )
    paused = chains.create(memory_db, "p4")
    chains.update_state(memory_db, paused["id"], 0, status=chains.STATUS_PAUSED)

    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db))
    daemon.tick_once()

    assert dispatched["advance"] == [enrolled["id"], planning["id"]]
    assert dispatched["export"] == [exporting["id"]]
    assert dispatched["render"] == [rendering["id"]]


def test_one_chain_failure_does_not_block_others(
    memory_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = chains.create(memory_db, "p1")
    second = chains.create(memory_db, "p2")
    processed: list[str] = []

    def flaky_advance(context, chain_id, **kwargs):  # noqa: ANN001
        if chain_id == first["id"]:
            raise RuntimeError("boom")
        processed.append(chain_id)

    monkeypatch.setattr(
        daemon_mod.chain_reconciler, "advance_chain", flaky_advance
    )
    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db))

    # 不抛异常，且排在后面的链仍被处理。
    daemon.tick_once()
    assert processed == [second["id"]]


def test_locked_chain_skipped_on_overlapping_tick(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    chain = chains.create(memory_db, "p1")
    daemon = daemon_mod.ChainReconcileDaemon(_context(memory_db))
    lock = daemon._lock_for(chain["id"])
    lock.acquire()
    try:
        daemon.tick_once()
    finally:
        lock.release()

    assert dispatched["advance"] == []


def test_daemon_restart_recovers_runnable_chain_from_db(
    memory_db: sqlite3.Connection, dispatched: dict[str, list[str]]
) -> None:
    chain = chains.create(memory_db, "p1")
    chains.update_state(
        memory_db,
        chain["id"],
        0,
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_ANALYZING,
    )

    # 不保留任何内存状态：新实例仅凭库里的 running 链继续推进。
    daemon_mod.ChainReconcileDaemon(_context(memory_db)).tick_once()
    assert dispatched["advance"] == [chain["id"]]


def test_start_and_stop_joins_thread(
    memory_db: sqlite3.Connection,
) -> None:
    daemon = daemon_mod.ChainReconcileDaemon(
        _context(memory_db, {}), interval_s=60
    )
    daemon.start()
    assert daemon._thread is not None and daemon._thread.is_alive()

    daemon.stop(timeout=2)
    assert daemon._thread is None
