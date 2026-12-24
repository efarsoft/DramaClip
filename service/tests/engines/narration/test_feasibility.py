"""规划期可播性预检（feasibility.precheck_plan）单测。"""

from __future__ import annotations

from dramaclip.engines.narration import feasibility
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    TimelineSegment,
)


def _ultra_plan(hook_text: str, cta_text: str, pool: list[SceneCandidate]) -> PlanData:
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


def test_ultra_short_ok_when_a_candidate_fits_both_slots() -> None:
    plan = _ultra_plan(
        "钩" * 34,  # 34 字 ≈ 10.0s
        "收尾" * 2,  # 4 字 ≈ 1.18s
        [SceneCandidate(episode_id="ep1", start=20.0, end=25.0)],
    )
    result = feasibility.precheck_plan(plan, {"ep1": 30.0})
    assert result["status"] == "ok"
    assert {row["slot"] for row in result["slots"]} == {"hook-1", "cta-1"}
    assert all(row["verdict"] == "ok" for row in result["slots"])


def test_ultra_short_infeasible_when_hook_exceeds_all_windows() -> None:
    plan = _ultra_plan(
        "钩" * 340,  # 340 字 ≈ 100s，房前只有 20s
        "收尾",
        [SceneCandidate(episode_id="ep1", start=20.0, end=25.0)],
    )
    result = feasibility.precheck_plan(plan, {"ep1": 40.0})
    assert result["status"] == "infeasible"
    hook = next(row for row in result["slots"] if row["slot"] == "hook-1")
    assert hook["verdict"] == "infeasible"
    assert hook["available_s"] == 20.0
    assert hook["gap_s"] > 0
    assert "自动收短" in hook["reason"]
    assert result["note"] != ""


def test_ultra_short_tight_when_slots_fit_only_different_candidates() -> None:
    # 候选 A 窗前 5s / 集尾 20s；候选 B 窗前 20s / 集尾 1s。
    pool = [
        SceneCandidate(episode_id="epA", start=5.0, end=10.0),
        SceneCandidate(episode_id="epB", start=20.0, end=39.0),
    ]
    plan = _ultra_plan(
        "钩" * 34,  # 10s：只能进 B（20s）
        "收尾" * 3,  # 6 字≈1.76s：只能进 A（20s 尾量），进不了 B（1s）
        pool,
    )
    result = feasibility.precheck_plan(plan, {"epA": 30.0, "epB": 40.0})
    assert result["status"] == "tight"
    assert all(row["verdict"] == "tight" for row in result["slots"])


def test_ultra_short_unknown_without_source_durations() -> None:
    plan = _ultra_plan("钩子", "收尾", [SceneCandidate(episode_id="ep1", start=20.0, end=25.0)])
    result = feasibility.precheck_plan(plan, {})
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


def test_build_ultra_short_attaches_pace_note_only_when_durations_known() -> None:
    from dramaclip.engines.narration.casting import EpisodeScene
    from dramaclip.engines.narration.models import StrategySpec
    from dramaclip.engines.narration.modes_w5 import build_ultra_short

    scene = EpisodeScene(
        number=1, episode_id="ep1", start=20.0, end=45.0, score=90, scene_index=0
    )
    with_durations = build_ultra_short(
        [scene], StrategySpec(), material=None, source_durations={"ep1": 60.0}
    )
    notes = {item.id: item.pace_note for item in with_durations.narration_texts}
    assert notes["hook-1"].startswith("可用画面最多约")
    assert notes["cta-1"].startswith("可用画面最多约")
    without = build_ultra_short([scene], StrategySpec(), material=None, source_durations=None)
    assert all(item.pace_note == "" for item in without.narration_texts)
