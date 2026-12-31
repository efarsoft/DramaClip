"""chain_reconcile 纯决策：分析终态、规划崩溃认领、部分失败软化与叫人分支。

这些分支对应无人值守实施案 §3.2 的幂等反例；决策层不碰数据库与 LLM，执行器接线
（CAS、plan_variants、auto_export）在集成测试中另覆盖。
"""

from __future__ import annotations

import pytest

from dramaclip.flows import chain_reconcile as rec
from dramaclip.infra.storage.repos import production_chains as chains


def _snapshot(**overrides) -> rec.ChainSnapshot:
    base = dict(
        status=chains.STATUS_RUNNING,
        stage=chains.STAGE_ANALYZING,
        plan_batch_id=None,
        active_ingest=False,
        asr_blocker=None,
        done_episodes=3,
    )
    base.update(overrides)
    return rec.ChainSnapshot(**base)


@pytest.mark.parametrize(
    "status",
    [
        chains.STATUS_PAUSED,
        chains.STATUS_WAITING_HUMAN,
        chains.STATUS_DONE,
        chains.STATUS_FAILED_FATAL,
        chains.STATUS_CANCELLED,
    ],
)
def test_human_and_terminal_chains_are_not_auto_advanced(status: str) -> None:
    decision = rec.decide(_snapshot(status=status, done_episodes=10))
    assert decision.action == rec.NOOP


def test_enrolled_without_stage_is_treated_as_analyzing() -> None:
    decision = rec.decide(_snapshot(status=chains.STATUS_ENROLLED, stage=""))
    assert decision.action == rec.START_PLAN
    assert decision.stage == chains.STAGE_PLANNING


def test_analyzing_waits_on_active_ingest_even_with_asr_warning() -> None:
    decision = rec.decide(
        _snapshot(active_ingest=True, asr_blocker="缺模型", done_episodes=0)
    )
    assert decision.action == rec.STAY
    assert decision.stage == chains.STAGE_ANALYZING


def test_analyzing_with_done_episodes_starts_planning() -> None:
    decision = rec.decide(_snapshot(done_episodes=2))
    assert decision.action == rec.START_PLAN
    assert decision.stage == chains.STAGE_PLANNING


def test_analyzing_zero_done_with_asr_blocker_asks_human() -> None:
    decision = rec.decide(
        _snapshot(done_episodes=0, asr_blocker="未识别到 ASR 模型")
    )
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_ASR_UNAVAILABLE


def test_analyzing_zero_done_without_blocker_reports_failure_state() -> None:
    decision = rec.decide(_snapshot(done_episodes=0))
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_ANALYSIS_FAILED


def test_planning_active_batch_waits() -> None:
    for job_status in ("pending", "running"):
        decision = rec.decide(
            _snapshot(
                stage=chains.STAGE_PLANNING,
                plan_batch_id="b1",
                plan_job_status=job_status,
            )
        )
        assert decision.action == rec.STAY
        assert decision.batch_id == "b1"


@pytest.mark.parametrize("job_status", ["completed", "failed", "cancelled"])
def test_planning_terminal_with_candidates_enters_exporting(
    job_status: str,
) -> None:
    # 非致命失败/取消但已有落库方案时不丢弃成果（规划批软化语义）。
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status=job_status,
            plan_candidate_count=4,
        )
    )
    assert decision.action == rec.ENTER_EXPORTING
    assert decision.stage == chains.STAGE_EXPORTING
    assert decision.batch_id == "b1"


def test_planning_failed_without_candidates_retries_within_budget() -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status="failed",
            plan_candidate_count=0,
            plan_job_error="LLM 网关超时",
        )
    )
    assert decision.action == rec.RETRY_PLAN
    assert decision.stage == chains.STAGE_PLANNING
    assert decision.batch_id == "b1"


def test_planning_failed_after_budget_exhausted_asks_human() -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status="failed",
            plan_candidate_count=0,
            plan_job_error="LLM 网关超时",
            plan_retry_rounds=rec.PLAN_RETRY_BUDGET,
        )
    )
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_PLAN_FAILED


@pytest.mark.parametrize("error", ["401 鉴权失败", "磁盘空间不足"])
def test_planning_failed_with_fatal_error_asks_human_without_retry(error: str) -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status="failed",
            plan_candidate_count=0,
            plan_job_error=error,
        )
    )
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_PLAN_FAILED


def test_planning_cancelled_without_candidates_asks_human_without_retry() -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status="cancelled",
        )
    )
    assert decision.reason_code == rec.REASON_PLAN_CANCELLED


def test_planning_completed_without_candidates_is_empty() -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status="completed",
        )
    )
    assert decision.reason_code == rec.REASON_PLAN_EMPTY


def test_planning_missing_job_record_without_candidates_is_unknown() -> None:
    # 作业被清理且无方案：不静默重跑 LLM，叫人确认。
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id="b1",
            plan_job_status=None,
        )
    )
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_PLAN_STATE_UNKNOWN


def test_planning_without_batch_claims_active_project_job_first() -> None:
    decision = rec.decide(
        _snapshot(
            stage=chains.STAGE_PLANNING,
            plan_batch_id=None,
            active_plan_id="orphan-batch",
            done_episodes=5,
        )
    )
    assert decision.action == rec.CLAIM_PLAN
    assert decision.batch_id == "orphan-batch"


def test_planning_without_batch_or_active_starts_new() -> None:
    decision = rec.decide(
        _snapshot(stage=chains.STAGE_PLANNING, done_episodes=5)
    )
    assert decision.action == rec.START_PLAN


def test_planning_without_any_analyzed_episode_asks_human() -> None:
    decision = rec.decide(
        _snapshot(stage=chains.STAGE_PLANNING, done_episodes=0)
    )
    assert decision.action == rec.WAIT_HUMAN
    assert decision.reason_code == rec.REASON_NO_ANALYZED_EPISODE


@pytest.mark.parametrize("stage", [chains.STAGE_EXPORTING, chains.STAGE_RENDERING])
def test_later_stages_are_not_driven_by_analysis_planning_decisions(
    stage: str,
) -> None:
    decision = rec.decide(_snapshot(stage=stage, plan_batch_id="b1"))
    assert decision.action == rec.STAY
    assert decision.stage == stage
