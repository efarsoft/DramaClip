"""规划期可播性预检（feasibility.precheck_plan）单测。"""

from __future__ import annotations

from dramaclip.engines.narration import feasibility
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    TimelineSegment,
)


def _legacy_ultra_plan(hook_text: str, cta_text: str, pool: list[SceneCandidate]) -> PlanData:
    """旧 ultra_short_hook 方案行形状：候选池无 slot_id，走通用池预检口径。"""
    return PlanData(
        mode="ultra_short_hook",
        narration_texts=[
            NarrationText(id="hook-1", text=hook_text, brief="钩子"),
            NarrationText(id="cta-1", text=cta_text, brief="CTA"),
        ],
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=10.0, end=20.0, audio="narration", narration_id="hook-1"
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=25.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=25.0, end=30.0, audio="narration", narration_id="cta-1"
            ),
        ],
        scene_pool=pool,
    )


def test_legacy_ultra_plan_uses_general_pool_precheck() -> None:
    plan = _legacy_ultra_plan(
        "钩" * 12,  # ≈3.5s
        "收尾",  # 2 字 ≈0.6s
        [SceneCandidate(episode_id="ep1", start=20.0, end=25.0)],
    )
    result = feasibility.precheck_plan(plan, {"ep1": 30.0})
    assert result["status"] == "ok"
    assert {row["slot"] for row in result["slots"]} == {"hook-1", "cta-1"}
    assert all(row["verdict"] == "ok" for row in result["slots"])


def test_legacy_ultra_plan_flags_infeasible_when_pool_window_too_short() -> None:
    plan = _legacy_ultra_plan(
        "钩" * 340,  # 340 字 ≈ 100s，候选窗只有 5s
        "收尾",
        [SceneCandidate(episode_id="ep1", start=20.0, end=25.0)],
    )
    result = feasibility.precheck_plan(plan, {"ep1": 40.0})
    assert result["status"] == "infeasible"
    hook = next(row for row in result["slots"] if row["slot"] == "hook-1")
    assert hook["verdict"] == "infeasible"
    assert hook["available_s"] == 5.0
    assert hook["gap_s"] > 0


def test_unknown_without_scene_pool() -> None:
    plan = PlanData(
        mode="ultra_short_hook",
        narration_texts=[NarrationText(id="hook-1", text="钩子", brief="钩子")],
        timeline=[],
        scene_pool=[],
    )
    result = feasibility.precheck_plan(plan, {"ep1": 30.0})
    assert result["status"] == "unknown"
    assert result["slots"] == []


def test_pool_mode_flags_slot_over_candidate_length() -> None:
    plan = PlanData(
        mode="cross_narration",
        narration_texts=[
            NarrationText(id="cross-1", text="解" * 100, brief="桥 1"),  # 29.4s
            NarrationText(id="cross-2", text="桥", brief="桥 2"),  # 1.0s
        ],
        timeline=[
            TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=5.0, end=9.0, audio="narration", narration_id="cross-1"
            ),
        ],
        scene_pool=[
            SceneCandidate(episode_id="ep1", start=0.0, end=6.0, slot_id="cross-1"),
            SceneCandidate(episode_id="ep1", start=0.0, end=5.0, slot_id="cross-2"),
        ],
    )
    result = feasibility.precheck_plan(plan, {})
    assert result["status"] == "infeasible"
    first = next(row for row in result["slots"] if row["slot"] == "cross-1")
    assert first["verdict"] == "infeasible"
    assert first["available_s"] == 6.0
    second = next(row for row in result["slots"] if row["slot"] == "cross-2")
    assert second["verdict"] == "ok"


def test_budget_note_is_soft_reference_with_char_budget() -> None:
    note = feasibility.budget_note(10.0)
    assert "10.0 秒" in note
    assert "34 字" in note  # int(10 * 3.4)
    assert feasibility.budget_note(0.0) == ""


def test_cursor_mode_final_windows_are_written_as_slot_capacity_notes() -> None:
    plan = PlanData(
        mode="dual_host_chat",
        narration_texts=[
            NarrationText(id="dual-1", brief="回应"),
            NarrationText(id="dual-2", brief="追问"),
        ],
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=6.0, audio="ducked",
                narration_id="dual-1",
            ),
            TimelineSegment(
                episode_id="ep1", start=6.0, end=8.0, audio="ducked",
                narration_id="dual-2",
            ),
        ],
    )

    updated = feasibility.apply_planned_window_notes(plan)

    assert "6.0 秒" in updated.narration_texts[0].pace_note
    assert "20 字" in updated.narration_texts[0].pace_note
    assert "2.0 秒" in updated.narration_texts[1].pace_note
    # 极短窗仍给模型一个能成句的下限，而不是算出 0 字。
    assert "8 字" in updated.narration_texts[1].pace_note


def test_cloud_tts_uses_faster_planning_rate_for_window_notes() -> None:
    plan = PlanData(
        mode="dual_host_chat",
        narration_texts=[NarrationText(id="dual-1")],
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=6.0, audio="ducked",
                narration_id="dual-1",
            )
        ],
    )

    updated = feasibility.apply_planned_window_notes(
        plan, {"tts.engine": "cosyvoice_cloud"}
    )

    assert "26 字" in updated.narration_texts[0].pace_note


def test_dynamic_selection_modes_do_not_receive_fixed_window_caps() -> None:
    plan = PlanData(
        mode="cross_narration",
        narration_texts=[NarrationText(id="cross-1", brief="桥段")],
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="narration",
                narration_id="cross-1",
            )
        ],
    )

    updated = feasibility.apply_planned_window_notes(plan)

    assert updated.narration_texts[0].pace_note == ""
