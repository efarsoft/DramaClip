"""自动链预算与熔断纯策略：默认钳制、持久用量口径、连败归约。"""

from __future__ import annotations

from dramaclip.flows import autopilot, job_errors


def test_load_policy_uses_registered_defaults() -> None:
    policy = autopilot.load_policy({})

    assert policy.enabled is True
    assert policy.batch_exports == 10
    assert policy.project_export_cap == 100
    assert policy.failure_limit == 3


def test_load_policy_respects_explicit_disable() -> None:
    policy = autopilot.load_policy({"autopilot.enabled_global": "false"})

    assert policy.enabled is False


def test_load_policy_clamps_dirty_and_out_of_range_values() -> None:
    policy = autopilot.load_policy({
        "autopilot.enabled_global": "true",
        "autopilot.batch_exports": "999",
        "autopilot.max_exports_per_project": "0",
        "autopilot.max_consecutive_failures": "not-a-number",
    })

    assert policy.enabled is True
    assert policy.batch_exports == autopilot.MAX_BATCH_EXPORTS_HARD
    assert policy.project_export_cap == 1
    # 脏值先由 config 回退 DEFAULTS，再进入区间钳制。
    assert policy.failure_limit == 3


def test_count_export_usage_counts_accepted_statuses_only() -> None:
    rows = [
        {"status": "pending"},
        {"status": "running"},
        {"status": "completed"},
        {"status": "failed"},
        {"status": "cancelled"},
        {},
    ]

    assert autopilot.count_export_usage(rows) == 4


def test_batch_limit_is_min_of_request_and_project_remaining() -> None:
    remaining = autopilot.batch_limit_for_remaining

    assert remaining(requested_batch=10, used=95, project_cap=100) == 5
    assert remaining(requested_batch=10, used=100, project_cap=100) == 0
    assert remaining(requested_batch=3, used=10, project_cap=100) == 3


def test_fatal_stop_opens_circuit_immediately() -> None:
    circuit = autopilot.observe_export_batch(
        previous_streak=0,
        failure_limit=3,
        submitted=0,
        stop_reason=job_errors.STOP_FATAL,
    )

    assert circuit.open is True
    assert circuit.reason == job_errors.STOP_FATAL


def test_successful_submission_resets_transient_streak() -> None:
    circuit = autopilot.observe_export_batch(
        previous_streak=2,
        failure_limit=3,
        submitted=1,
        failed_transient=1,
    )

    assert circuit.open is False
    assert circuit.streak == 0


def test_cost_skips_and_content_rejections_do_not_grow_streak() -> None:
    circuit = autopilot.observe_export_batch(
        previous_streak=1,
        failure_limit=3,
        submitted=0,
        failed_transient=0,
    )

    assert circuit.open is False
    assert circuit.streak == 1


def test_chain_settings_override_batch_limit_with_clamp() -> None:
    base = autopilot.load_policy({})

    assert autopilot.policy_for_chain(base, {"batch_exports": 2}).batch_exports == 2
    assert (
        autopilot.policy_for_chain(base, {"batch_exports": 9999}).batch_exports
        == autopilot.MAX_BATCH_EXPORTS_HARD
    )


def test_chain_settings_ignore_dirty_or_missing_batch_override() -> None:
    base = autopilot.load_policy({})

    assert autopilot.policy_for_chain(base, None) is base
    assert autopilot.policy_for_chain(base, {}) is base
    assert autopilot.policy_for_chain(base, {"batch_exports": "x"}) is base
    assert autopilot.policy_for_chain(base, {"batch_exports": True}) is base
    # 非预算键不影响基线。
    assert autopilot.policy_for_chain(base, {"mode": "quick"}) is base


def test_quality_replan_uses_budget_and_plan_ids() -> None:
    decision = autopilot.quality_replan_decision(
        rejected=[
            {"plan_id": "p1", "reason_code": "quality_hold"},
            {"plan_id": "p2", "reason_code": "quality_hold"},
        ],
        replan_rounds=0,
        max_replans=1,
    )

    assert decision.allowed is True
    assert decision.plan_ids == ("p1", "p2")
    assert decision.next_round == 1


def test_quality_replan_stops_after_budget() -> None:
    decision = autopilot.quality_replan_decision(
        rejected=[{"plan_id": "p1", "reason_code": "quality_hold"}],
        replan_rounds=1,
        max_replans=1,
    )

    assert decision.allowed is False
    assert decision.reason_code == "quality_hold"


def test_non_repairable_rejection_is_not_auto_replanned() -> None:
    decision = autopilot.quality_replan_decision(
        rejected=[{"plan_id": "p1", "reason_code": "voice_unavailable"}],
        replan_rounds=0,
        max_replans=2,
    )

    assert decision.allowed is False
    assert decision.plan_ids == ()


def test_transient_failures_accumulate_until_circuit_opens() -> None:
    first = autopilot.observe_export_batch(
        previous_streak=0,
        failure_limit=3,
        submitted=0,
        failed_transient=2,
    )
    assert first.open is False
    assert first.streak == 2

    second = autopilot.observe_export_batch(
        previous_streak=first.streak,
        failure_limit=3,
        submitted=0,
        failed_transient=1,
    )
    assert second.open is True
    assert second.reason == job_errors.STOP_FAILURE_CIRCUIT
