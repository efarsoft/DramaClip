"""模式结构审查（mode_audit）单测：每条判据都要能区分「结构成立」与「结构走样」。

只测本模块自己的判据，不重测 audit / selfcheck 的规则。
"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import mode_audit
from dramaclip.engines.narration.casting import EpisodeMaterial
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)


def _seg(
    episode_id: str = "ep1",
    start: float = 0.0,
    end: float = 5.0,
    *,
    audio: str = "original",
    narration_id: str | None = None,
    subtitle_text: str | None = None,
) -> TimelineSegment:
    return TimelineSegment(
        episode_id=episode_id,
        start=start,
        end=end,
        audio=audio,  # type: ignore[arg-type]
        narration_id=narration_id,
        subtitle_text=subtitle_text,
    )


def _material(*spans: tuple[float, float]) -> dict[str, EpisodeMaterial]:
    return {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=s, end=e, text="台词")
                for s, e in spans
            ],
        )
    }


def _rules(plan: PlanData, **kwargs: object) -> set[str]:
    report = mode_audit.audit_mode(plan, **kwargs)  # type: ignore[arg-type]
    return {f.rule_id for f in report.findings if not f.passed}


def test_empty_timeline_is_hard() -> None:
    report = mode_audit.audit_mode(PlanData(mode="raw_clip"))
    assert [f.rule_id for f in report.findings] == ["MODE_EMPTY_TIMELINE"]
    assert report.findings[0].severity == "hard"


def test_clean_raw_clip_passes() -> None:
    plan = PlanData(mode="raw_clip", timeline=[_seg(start=0, end=10)])
    assert _rules(plan, material=_material((1.0, 8.0))) == set()


def test_raw_clip_with_narration_segment_is_hard() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[_seg(), _seg(start=5, end=10, audio="narration", narration_id="n-1")],
    )
    assert "MODE_RAW_NOT_ORIGINAL" in _rules(plan)


def test_raw_clip_silent_window_is_soft() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[_seg(start=0, end=5), _seg(start=20, end=25)],
    )
    # 台词只落在 0-5，第二段是哑段
    found = _rules(plan, material=_material((1.0, 4.0)))
    assert "MODE_RAW_DIALOGUE_GAP" in found


def test_raw_clip_without_material_does_not_guess() -> None:
    plan = PlanData(mode="raw_clip", timeline=[_seg()])
    assert _rules(plan) == set()


def test_intro_requires_intro_slot_and_soft_cta() -> None:
    """CTA 可选：缺 cta-1 只作软提醒，不再挂 hard。"""
    plan = PlanData(
        mode="intro_narration",
        timeline=[_seg(audio="narration", narration_id="n-1")],
    )
    report = mode_audit.audit_mode(plan)
    by_id = {f.rule_id: f for f in report.findings if not f.passed}
    assert {"MODE_INTRO_SLOT_MISSING", "MODE_INTRO_NO_CTA"} <= set(by_id)
    assert by_id["MODE_INTRO_SLOT_MISSING"].severity == "hard"
    assert by_id["MODE_INTRO_NO_CTA"].severity == "soft"


def test_intro_with_slots_passes() -> None:
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            _seg(start=0, end=4, audio="narration", narration_id="intro-1"),
            _seg(start=4, end=10),
            _seg(start=10, end=12, audio="narration", narration_id="cta-1"),
        ],
    )
    assert _rules(plan) == set()


def test_overlapping_voiceover_bed_windows_are_not_order_inverted() -> None:
    """旁白压底窗与后续原声窗重叠时，起点仍在前进，不是时间倒序。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            _seg(start=96.42, end=103.01, audio="narration", narration_id="cross-1"),
            _seg(start=101.75, end=108.75),
        ],
    )
    assert "MODE_ORDER_INVERTED" not in _rules(plan)


def test_intro_cold_open_can_return_to_story_start() -> None:
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            _seg(start=85.83, end=89.75, audio="narration", narration_id="intro-1"),
            _seg(start=1.25, end=5.25),
            _seg(start=5.25, end=8.23),
        ],
    )
    assert "MODE_ORDER_INVERTED" not in _rules(plan)


def test_intro_second_backward_jump_still_warns() -> None:
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            _seg(start=85.0, end=90.0, audio="narration", narration_id="intro-1"),
            _seg(start=1.0, end=5.0),
            _seg(start=5.0, end=10.0),
            _seg(start=40.0, end=45.0),
            _seg(start=20.0, end=25.0),
        ],
    )
    assert "MODE_ORDER_INVERTED" in _rules(plan)


def test_cross_three_same_audio_is_not_alternating() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            _seg(start=0, end=5, audio="narration", narration_id="n-1"),
            _seg(start=5, end=10, audio="narration", narration_id="n-2"),
            _seg(start=10, end=15, audio="narration", narration_id="n-3"),
        ],
    )
    assert "MODE_CROSS_NOT_ALTERNATING" in _rules(plan)


def test_cross_alternating_passes() -> None:
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            _seg(start=0, end=5, audio="narration", narration_id="n-1"),
            _seg(start=5, end=10),
            _seg(start=10, end=15, audio="narration", narration_id="n-2"),
            _seg(start=15, end=20),
        ],
    )
    assert _rules(plan) == set()


def test_dual_host_single_voice_is_hard() -> None:
    plan = PlanData(
        mode="dual_host_chat",
        timeline=[
            _seg(start=0, end=5, audio="ducked", narration_id="dual-1"),
            _seg(start=5, end=10, audio="ducked", narration_id="dual-2"),
        ],
        narration_texts=[
            NarrationText(id="dual-1", voice="A"),
            NarrationText(id="dual-2", voice="A"),
        ],
    )
    assert "MODE_DUAL_SINGLE_VOICE" in _rules(plan)


def test_dual_host_alternating_passes() -> None:
    plan = PlanData(
        mode="dual_host_chat",
        timeline=[
            _seg(start=0, end=3, audio="original"),
            _seg(start=3, end=8, audio="ducked", narration_id="dual-1"),
            _seg(start=8, end=11, audio="original"),
            _seg(start=11, end=16, audio="ducked", narration_id="dual-2"),
        ],
        narration_texts=[
            NarrationText(id="dual-1", voice="A"),
            NarrationText(id="dual-2", voice="B"),
        ],
    )
    assert _rules(plan) == set()


def test_dual_host_without_original_evidence_is_soft() -> None:
    plan = PlanData(
        mode="dual_host_chat",
        timeline=[
            _seg(start=0, end=5, audio="ducked", narration_id="dual-1"),
            _seg(start=5, end=10, audio="ducked", narration_id="dual-2"),
        ],
        narration_texts=[
            NarrationText(id="dual-1", voice="A"),
            NarrationText(id="dual-2", voice="B"),
        ],
    )
    assert "MODE_DUAL_NO_EVIDENCE" in _rules(plan)


def test_monologue_with_two_voices_is_hard() -> None:
    plan = PlanData(
        mode="inner_monologue",
        timeline=[_seg(start=0, end=5, audio="narration", narration_id="os-1")],
        narration_texts=[NarrationText(id="os-1", voice="A")],
    )
    plan = plan.model_copy(
        update={
            "narration_texts": [
                NarrationText(id="os-1", voice="A"),
                NarrationText(id="os-2", voice="B"),
            ]
        }
    )
    assert "MODE_MONO_MULTI_VOICE" in _rules(plan)


def test_dialogue_outside_declared_episodes_is_hard() -> None:
    plan = PlanData(
        mode="dialogue_narration",
        timeline=[_seg(episode_id="ep1", start=0, end=5), _seg(episode_id="ep9", start=5, end=9)],
    )
    assert "MODE_DIALOGUE_EPISODE_SHIFT" in _rules(plan, episodes=["ep1", "ep2"])


def test_dialogue_within_declared_episodes_passes() -> None:
    plan = PlanData(
        mode="dialogue_narration",
        timeline=[_seg(episode_id="ep1", start=0, end=5), _seg(episode_id="ep2", start=5, end=9)],
    )
    assert _rules(plan, episodes=["ep1", "ep2"]) == set()


def test_nonpositive_duration_is_hard() -> None:
    plan = PlanData(mode="raw_clip", timeline=[_seg(start=5, end=5)])
    assert "MODE_NONPOSITIVE_DURATION" in _rules(plan)


def _long_story(*blocks: tuple[str, str]) -> PlanData:
    """(集 id, 首段 audio) → 长剧情时间轴；每个集块后面跟一段原声正文。"""
    timeline = []
    for index, (episode_id, intro_audio) in enumerate(blocks):
        base = index * 20.0
        timeline.append(
            _seg(
                episode_id=episode_id,
                start=base,
                end=base + 5,
                audio=intro_audio,
                narration_id=f"long{index + 1}-intro",
            )
        )
        timeline.append(_seg(episode_id=episode_id, start=base + 5, end=base + 12))
    return PlanData(
        mode="long_story",
        timeline=timeline,
        narration_texts=[
            NarrationText(id=f"long{index + 1}-intro", voice="A") for index in range(len(blocks))
        ],
    )


def test_long_story_two_episodes_passes() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "ducked"))
    assert _rules(plan) == set()


def test_long_story_going_back_to_a_used_episode_is_hard() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "ducked"), ("ep1", "ducked"))
    assert "MODE_LONG_EPISODE_INTERLEAVED" in _rules(plan)


def test_long_story_missing_intro_is_hard() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "original"))
    assert "MODE_LONG_INTRO_MISSING" in _rules(plan)


def test_long_story_single_episode_is_soft() -> None:
    plan = _long_story(("ep1", "ducked"))
    assert "MODE_LONG_TOO_SHORT" in _rules(plan)


def test_long_story_without_original_is_soft() -> None:
    plan = PlanData(
        mode="long_story",
        timeline=[
            _seg(episode_id="ep1", start=0, end=5, audio="ducked", narration_id="long1-intro"),
            _seg(episode_id="ep1", start=5, end=10, audio="ducked", narration_id="long1-a"),
            _seg(episode_id="ep2", start=0, end=5, audio="ducked", narration_id="long2-intro"),
            _seg(episode_id="ep2", start=5, end=10, audio="ducked", narration_id="long2-a"),
        ],
        narration_texts=[
            NarrationText(id=f"long{index}-{suffix}", voice="A")
            for index in (1, 2)
            for suffix in ("intro", "a")
        ],
    )
    assert "MODE_LONG_NO_ORIGINAL" in _rules(plan)


def test_long_story_skipping_an_episode_is_hard() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep3", "ducked"))
    material = {
        "ep1": EpisodeMaterial(number=1, asr=[]),
        "ep3": EpisodeMaterial(number=3, asr=[]),
    }
    report = mode_audit.audit_mode(plan, material=material)
    skipped = [f for f in report.findings if f.rule_id == "MODE_LONG_EPISODE_SKIPPED"]
    assert skipped and skipped[0].severity == "hard", "第 1 集直接跳到第 3 集是 L0 硬伤"


def test_long_story_consecutive_episodes_pass_with_material() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "ducked"))
    material = {
        "ep1": EpisodeMaterial(number=1, asr=[]),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    assert _rules(plan, material=material) == set()


def test_long_story_names_the_episode_missing_original() -> None:
    plan = PlanData(
        mode="long_story",
        timeline=[
            _seg(episode_id="ep1", start=0, end=5, audio="ducked", narration_id="long1-intro"),
            _seg(episode_id="ep1", start=5, end=10, audio="ducked", narration_id="long1-a"),
            _seg(episode_id="ep2", start=0, end=5, audio="ducked", narration_id="long2-intro"),
            _seg(episode_id="ep2", start=5, end=10, audio="original"),
        ],
        narration_texts=[
            NarrationText(id=f"long{index}-{suffix}", voice="A")
            for index in (1, 2)
            for suffix in ("intro", "a")
        ],
    )
    report = mode_audit.audit_mode(plan)
    finding = next(f for f in report.findings if f.rule_id == "MODE_LONG_NO_ORIGINAL")
    assert "ep1" in finding.message, "缺原声要逐集点名，而不是只说全片"


def test_long_story_closing_without_hook_is_soft() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "ducked"))
    material = {
        "ep1": EpisodeMaterial(
            number=1, asr=[AsrSegment(start=5, end=11, text="我还想再看他一眼")]
        ),
        "ep2": EpisodeMaterial(
            number=2, asr=[AsrSegment(start=25, end=31, text="你到底是谁？")]
        ),
    }
    report = mode_audit.audit_mode(plan, material=material)
    finding = next(f for f in report.findings if f.rule_id == "MODE_LONG_NO_CLOSING_HOOK")
    assert finding.severity == "soft"
    assert "第1集" in finding.message
    assert "第2集" not in finding.message


def test_long_story_closing_with_hook_passes() -> None:
    plan = _long_story(("ep1", "ducked"), ("ep2", "ducked"))
    material = {
        "ep1": EpisodeMaterial(
            number=1, asr=[AsrSegment(start=5, end=11, text="他到底想干什么？")]
        ),
        "ep2": EpisodeMaterial(
            number=2, asr=[AsrSegment(start=25, end=31, text="这下完了……")]
        ),
    }
    assert "MODE_LONG_NO_CLOSING_HOOK" not in _rules(plan, material=material)


def test_apply_writes_defects_into_plan() -> None:
    plan = PlanData(mode="raw_clip", timeline=[_seg(start=5, end=5)])
    audited = mode_audit.apply(plan)
    assert audited.defects
    assert audited.defects[0]["target"] == "mode"
    assert audited.defects[0]["layer"] == "structure"


def test_apply_keeps_existing_defects() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[_seg(start=5, end=5)],
        defects=[{"target": "copy", "rule_id": "X"}],
    )
    audited = mode_audit.apply(plan)
    assert [d["target"] for d in audited.defects] == ["copy", "mode"]
