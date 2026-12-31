"""扫集后自动 enroll：总开关、import 触发来源与活跃链幂等。"""

from __future__ import annotations

import sqlite3

from dramaclip.flows import chain_enrollment
from dramaclip.infra.storage.repos import production_chains as chains


def test_explicit_disable_creates_nothing(memory_db: sqlite3.Connection) -> None:
    settings = {"autopilot.enabled_global": "false"}
    assert chain_enrollment.enroll_for_import(memory_db, "p1", settings) is None
    assert chains.list_by_project(memory_db, "p1") == []


def test_default_settings_enroll_with_dialogue_plan(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(memory_db, "p1", {})

    assert chain is not None
    assert chain["trigger_source"] == chains.TRIGGER_IMPORT
    assert chain["settings"] == {
        "plan": {"modes": ["dialogue_narration"], "k": 1}
    }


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


def test_enabled_default_plan_snapshot_is_copied_into_chain(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "true",
            "autopilot.default_plan_modes": "dialogue_narration,cross_narration",
            "autopilot.default_plan_k": "2",
        },
    )

    assert chain is not None
    assert chain["settings"] == {
        "plan": {
            "modes": ["dialogue_narration", "cross_narration"],
            "k": 2,
        }
    }


def test_default_plan_not_applied_when_switch_off(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "false",
            "autopilot.default_plan_modes": "dialogue_narration",
            "autopilot.default_plan_k": "2",
        },
    )

    assert chain is not None
    assert chain["settings"] == {}


def test_default_plan_without_modes_is_not_invented(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "true",
            "autopilot.default_plan_modes": "  ,，",
        },
    )

    assert chain is not None
    assert chain["settings"] == {}


def test_default_plan_modes_normalized_and_k_clamped(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "true",
            "autopilot.default_plan_modes": " raw_clip，raw_clip, dialogue_narration ",
            "autopilot.default_plan_k": "99",
        },
    )

    assert chain is not None
    assert chain["settings"] == {
        "plan": {
            "modes": ["raw_clip", "dialogue_narration"],
            "k": 8,
        }
    }

    bad_k = chain_enrollment.enroll_for_import(
        memory_db,
        "p2",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "true",
            "autopilot.default_plan_modes": "raw_clip",
            "autopilot.default_plan_k": "not-a-number",
        },
    )
    assert bad_k is not None
    assert bad_k["settings"] == {"plan": {"modes": ["raw_clip"], "k": 1}}


def test_explicit_chain_plan_overrides_global_default(
    memory_db: sqlite3.Connection,
) -> None:
    chain = chain_enrollment.enroll_for_import(
        memory_db,
        "p1",
        {
            "autopilot.enabled_global": "true",
            "autopilot.default_plan_enabled": "true",
            "autopilot.default_plan_modes": "dialogue_narration",
        },
        chain_settings={"plan": {"modes": ["raw_clip"], "k": 3}},
    )

    assert chain is not None
    assert chain["settings"] == {"plan": {"modes": ["raw_clip"], "k": 3}}
