"""扫集后自动 enroll：总开关、import 触发来源与活跃链幂等。"""

from __future__ import annotations

import sqlite3

from dramaclip.flows import chain_enrollment
from dramaclip.infra.storage.repos import production_chains as chains


def test_disabled_by_default_creates_nothing(memory_db: sqlite3.Connection) -> None:
    assert chain_enrollment.enroll_for_import(memory_db, "p1", {}) is None
    assert chains.list_by_project(memory_db, "p1") == []


def test_enabled_creates_import_chain_with_scope(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {"autopilot.enabled_global": "true"},
        scope={"episode_limit": 15},
    )

    assert chain is not None
    assert chain["trigger_source"] == chains.TRIGGER_IMPORT
    assert chain["status"] == chains.STATUS_ENROLLED
    assert chain["scope"] == {"episode_limit": 15}


def test_second_enroll_while_active_is_silent_noop(
    memory_db: sqlite3.Connection,
) -> None:
    settings = {"autopilot.enabled_global": "true"}
    first = chain_enrollment.enroll_for_import(memory_db, "p1", settings)
    assert first is not None

    second = chain_enrollment.enroll_for_import(memory_db, "p1", settings)
    assert second is None

    rows = chains.list_by_project(memory_db, "p1")
    assert [row["id"] for row in rows] == [first["id"]]


def test_enroll_after_previous_chain_terminal_creates_new(
    memory_db: sqlite3.Connection,
) -> None:
    settings = {"autopilot.enabled_global": "true"}
    first = chain_enrollment.enroll_for_import(memory_db, "p1", settings)
    assert first is not None
    chains.update_state(
        memory_db, first["id"], first["version"], status=chains.STATUS_DONE
    )

    second = chain_enrollment.enroll_for_import(memory_db, "p1", settings)
    assert second is not None and second["id"] != first["id"]
