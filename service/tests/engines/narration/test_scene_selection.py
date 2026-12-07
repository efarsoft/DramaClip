"""TTS 实测时长驱动选景：full/cross 应在候选窗里找可行组合，而不是重写或弃段。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.narration import pipeline
from dramaclip.engines.narration import synthesis as synthesis
from dramaclip.engines.narration.casting import stamp
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.modes_w5 import build_cross, refresh_cross_candidates
from dramaclip.engines.narration.modes_w8 import build_full
from dramaclip.engines.narration.scene_selection import (
    layout_after_tts,
    select_cross,
    select_full,
)
from dramaclip.engines.semantic.models import ConflictScore
from tests.tts_stub import StubTts


def _voice_slots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    plan: PlanData,
    durations: dict[str, float],
    source_durations: dict[str, float],
) -> PlanData:
    def probe(path: Path) -> float:
        return durations[str(Path(path).stem.split("-")[0])]

    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: StubTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", probe)
    return pipeline.synthesize_narration_texts(
        plan,
        {"tts.engine": "edge"},
        tmp_path,
        source_durations=source_durations,
    )


def test_full_measured_duration_selects_wider_candidate_without_rewrite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=20.0, end=30.0,
                audio="ducked", narration_id="full-1",  # type: ignore[arg-type]
            )
        ],
        narration_texts=[NarrationText(id="full-1", text="完整剧情文案")],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=20.0, end=30.0,
                slot_id="full-1", priority=0,
            ),
            SceneCandidate(
                episode_id="ep1", start=10.0, end=45.0,
                slot_id="full-1", priority=1,
            ),
        ],
    )
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"full": 18.0}, {"ep1": 60.0}
    )
    assert [(s.start, s.end) for s in result.timeline] == [(20.0, 38.0)]
    assert result.narration_texts[0].text == "完整剧情文案"


def test_full_global_search_keeps_all_slots_when_greedy_choice_would_block_next(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=10.0, end=20.0,
                audio="ducked", narration_id="full-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(
                episode_id="ep1", start=20.0, end=32.0,
                audio="ducked", narration_id="full-2",  # type: ignore[arg-type]
            ),
        ],
        narration_texts=[
            NarrationText(id="full-1", text="第一段"),
            NarrationText(id="full-2", text="第二段"),
        ],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=10.0, end=20.0,
                slot_id="full-1", priority=0,
            ),
            SceneCandidate(
                episode_id="ep1", start=0.0, end=50.0,
                slot_id="full-1", priority=1,
            ),
            SceneCandidate(
                episode_id="ep1", start=20.0, end=32.0,
                slot_id="full-2", priority=0,
            ),
        ],
    )
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"full": 12.0}, {"ep1": 60.0}
    )
    assert len(result.timeline) == 2
    assert result.timeline[0].end <= result.timeline[1].start
    assert result.timeline[0].start == 0.0
    assert result.timeline[1].start == 20.0


def test_cross_measured_bridge_moves_to_later_gap_without_drop() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=20.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
            TimelineSegment(episode_id="ep1", start=60.0, end=70.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=18.0, end=20.0,
                slot_id="cross-1", order=1, priority=0,
            ),
            SceneCandidate(
                episode_id="ep1", start=26.0, end=60.0,
                slot_id="cross-1", order=2, priority=1,
            ),
        ],
    )
    timeline, unplaced = select_cross(
        plan,
        {"cross-1": ("audio", "承接上一幕", 12.0)},
        {"ep1": 90.0},
    )
    assert unplaced == []
    assert [(s["start"], s["end"], s["audio"]) for s in timeline] == [
        (10.0, 18.0, "original"),
        (20.0, 26.0, "original"),
        (48.0, 60.0, "narration"),
        (60.0, 70.0, "original"),
    ]


def test_cross_reports_unplaced_only_when_no_candidate_fits() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=20.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=18.0, end=20.0,
                slot_id="cross-1", order=1,
            )
        ],
    )
    timeline, unplaced = select_cross(
        plan,
        {"cross-1": ("audio", "承接上一幕", 12.0)},
        {"ep1": 90.0},
    )
    assert [s["audio"] for s in timeline] == ["original", "original"]
    assert [item["slot"] for item in unplaced] == ["cross-1"]


def test_full_wide_candidate_cannot_drift_away_from_bound_scene() -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=40.0, end=50.0,
                audio="ducked", narration_id="full-1",  # type: ignore[arg-type]
            )
        ],
        narration_texts=[NarrationText(id="full-1", text="绑定在 40-50 秒的剧情")],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=0.0, end=20.0,
                slot_id="full-1", priority=0,
            )
        ],
    )
    timeline, unplaced = select_full(
        plan,
        {"full-1": ("audio", "绑定在 40-50 秒的剧情", 5.0)},
        {"ep1": 60.0},
    )
    assert timeline == []
    assert [item["slot"] for item in unplaced] == ["full-1"]


def test_builders_store_slot_bound_candidates() -> None:
    scenes = stamp(
        [
            (
                1,
                "ep1",
                [
                    ConflictScore(scene_index=0, start=10.0, end=30.0, score=90),
                    ConflictScore(scene_index=1, start=50.0, end=70.0, score=80),
                ],
            )
        ]
    )
    full = build_full(scenes, StrategySpec(), source_durations={"ep1": 100.0})
    assert full.scene_pool
    assert {item.slot_id for item in full.scene_pool} == {"full-1", "full-2"}
    cross = build_cross(
        scenes, StrategySpec(), source_durations={"ep1": 100.0}
    )
    assert cross.scene_pool
    assert {item.slot_id for item in cross.scene_pool} == {
        text.id for text in cross.narration_texts
    }
    assert build_cross(scenes, StrategySpec()).scene_pool == []


def test_cross_candidates_refresh_after_dialogue_snap() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=20.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    moved = plan.model_copy(
        update={
            "timeline": [
                plan.timeline[0].model_copy(update={"end": 19.0}),
                plan.timeline[1],
                plan.timeline[2],
            ]
        }
    )
    refreshed = refresh_cross_candidates(moved, {"ep1": 90.0})
    assert [(item.start, item.end) for item in refreshed.scene_pool] == [(19.0, 20.0)]


def test_cross_partial_pool_still_selects_available_bridge() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=20.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=26.0, end=28.0,
                audio="narration", narration_id="cross-2",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=28.0, end=36.0, audio="original"),
        ],
        narration_texts=[
            NarrationText(id="cross-1", text="第一桥"),
            NarrationText(id="cross-2", text="第二桥"),
        ],
        scene_pool=[
            SceneCandidate(
                episode_id="ep1", start=18.0, end=20.0,
                slot_id="cross-1", order=1,
            )
        ],
    )
    timeline, unplaced = layout_after_tts(
        plan,
        {
            "cross-1": ("audio", "第一桥", 2.0),
            "cross-2": ("audio", "第二桥", 2.0),
        },
        {"ep1": 90.0},
    )
    assert any(item.get("narration_id") == "cross-1" for item in timeline)
    assert [item["slot"] for item in unplaced] == ["cross-2"]


def test_full_without_complete_pool_keeps_legacy_layout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=10.0, end=20.0,
                audio="ducked", narration_id="full-1",  # type: ignore[arg-type]
            )
        ],
        narration_texts=[NarrationText(id="full-1", text="第一段")],
    )
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"full": 6.0}, {"ep1": 60.0}
    )
    assert [(s.start, s.end) for s in result.timeline] == [(10.0, 16.0)]
