"""质量门（Q1~Q5）确定性判据：每类已知问题都要能落成带原因码的问题单。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import (
    quality_gate,
    quality_score_feedback,
    variant_scoring,
)
from dramaclip.engines.narration.casting import EpisodeMaterial
from dramaclip.engines.narration.conversion import grade
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)
from dramaclip.engines.narration.retell import RetellReport


def _voiced(text: str = "总裁忽然摔门，她抬头冷笑。", *, mode: str = "full_narration") -> PlanData:
    return PlanData(
        mode=mode,
        timeline=[
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=3.0,
                audio="ducked",
                narration_id="n1",
            )
        ],
        narration_texts=[NarrationText(id="n1", text=text)],
    )


def _rows(plan: PlanData) -> list[dict[str, object]]:
    return [row for row in plan.defects if row.get("target") == "quality"]


def _codes(plan: PlanData) -> list[str]:
    return [str(row.get("reason_code")) for row in _rows(plan)]


@pytest.mark.parametrize(
    "opening",
    [
        "大家好，今天给大家讲这部剧。",
        "你好，我是解说小A。",
        "今天我们来聊聊这场恩怨。",
    ],
)
def test_greeting_or_self_intro_opening_fails_hook(opening: str) -> None:
    plan = quality_gate.apply(_voiced(opening), score_dims={"hook_power": 9.0})
    assert _codes(plan) == ["quality_hook_failed"]
    row = _rows(plan)[0]
    assert row["quality_level"] == "L1"
    assert row["dimension"] == "Q1"
    assert row["evidence"]
    assert grade(plan) == "needs_review"


@pytest.mark.parametrize("power", [1.0, 4.9])
def test_very_low_hook_power_fails(power: float) -> None:
    plan = quality_gate.apply(_voiced(), score_dims={"hook_power": power})
    row = _rows(plan)[0]
    assert _codes(plan) == ["quality_hook_failed"]
    assert row["quality_level"] == "L1"
    assert any("hook_power" in str(item) for item in row["evidence"])
    assert grade(plan) == "needs_review"


@pytest.mark.parametrize("power", [5.0, 6.0, 6.9])
def test_mid_hook_power_is_advisory_not_export_hold(power: float) -> None:
    plan = quality_gate.apply(_voiced(), score_dims={"hook_power": power})
    row = _rows(plan)[0]
    assert _codes(plan) == ["quality_hook_failed"]
    assert row["quality_level"] == "L2"
    assert row["severity"] == "soft"
    assert row["needs_human"] is False
    assert quality_gate.state_of_defects(plan.defects) == "pass"
    assert grade(plan) == "ready"


def test_score_batch_hook_regrade_uses_soft_row_for_mid_score() -> None:
    """尾部批量评分走 apply_hook，不能只在全量 apply 时放宽。"""
    plan = quality_gate.apply_hook(_voiced(), {"hook_power": 5.0})

    row = _rows(plan)[0]
    assert row["quality_level"] == "L2"
    assert quality_gate.state_of_defects(plan.defects) == "pass"
    assert grade(plan) == "ready"


def test_broad_low_score_is_l2_advisory_but_not_export_hold() -> None:
    """总分低且多个核心维度弱时提示人工复核，但不把 L2 变成导出硬拦截。"""
    dims = {
        "hook_power": 7.0,
        "rhythm": 5.0,
        "emotion_curve": 6.0,
        "conflict_clarity": 5.0,
        "cta_pull": 5.0,
        "visual_potential": 5.0,
    }
    plan = quality_score_feedback.apply_score_feedback(
        _voiced(mode="dual_host_chat"), dims, 5.62
    )

    row = next(r for r in _rows(plan) if r["reason_code"] == "quality_score_low")
    assert row["quality_level"] == "L2"
    assert row["severity"] == "soft"
    assert row["needs_human"] is False
    assert row["dimension"] == "overall"
    assert "5.62" in row["message"]
    assert "节奏" in " ".join(row["evidence"])
    assert quality_gate.state_of_defects(plan.defects) == "pass"
    assert grade(plan) == "ready"


def test_isolated_weak_dimensions_do_not_add_broad_score_row() -> None:
    """短剧评分波动大：一两个维度弱由专项规则/建议承接，不制造总分噪音。"""
    dims = {
        "hook_power": 7.0,
        "rhythm": 8.0,
        "emotion_curve": 5.0,
        "conflict_clarity": 5.0,
        "cta_pull": 8.0,
        "visual_potential": 8.0,
    }
    plan = quality_score_feedback.apply_score_feedback(_voiced(mode="intro_narration"), dims, 6.91)

    assert "quality_score_low" not in _codes(plan)


def test_score_feedback_clears_stale_low_score_after_improvement() -> None:
    low = {dim: 5.0 for dim in variant_scoring.DIMENSIONS}
    high = {dim: 8.0 for dim in variant_scoring.DIMENSIONS}
    first = quality_score_feedback.apply_score_feedback(_voiced(), low, 5.0)
    second = quality_score_feedback.apply_score_feedback(first, high, 8.0)

    assert "quality_score_low" in _codes(first)
    assert "quality_score_low" not in _codes(second)


def test_existing_hard_hook_failure_does_not_duplicate_broad_score_row() -> None:
    dims = {dim: 4.0 for dim in variant_scoring.DIMENSIONS}
    plan = quality_score_feedback.apply_score_feedback(_voiced(), dims, 4.0)

    assert _codes(plan) == ["quality_hook_failed"]
    assert quality_gate.state_of_defects(plan.defects) == "fail"


def test_score_feedback_respects_template_advisory_off() -> None:
    plan = _voiced().model_copy(
        update={
            "template_policy": {
                "quality": {"advisory_off": ["quality_score_low"]}
            }
        }
    )
    dims = {dim: 5.0 for dim in variant_scoring.DIMENSIONS}

    updated = quality_score_feedback.apply_score_feedback(plan, dims, 5.2)

    assert "quality_score_low" not in _codes(updated)


@pytest.mark.parametrize("dims", [None, {}, {"rhythm": 6.0}])
def test_missing_hook_power_is_untested_not_pass(dims: object) -> None:
    plan = quality_gate.apply(_voiced(), score_dims=dims)
    assert _codes(plan) == ["quality_hook_untested"]
    assert quality_gate.state_of_defects(plan.defects) == "untested"
    assert grade(plan) == "needs_review"


def test_clean_plan_passes_without_false_kill() -> None:
    plan = quality_gate.apply(_voiced(), score_dims={"hook_power": 7.0})
    assert _codes(plan) == []
    assert quality_gate.state_of_defects(plan.defects) == "pass"
    assert grade(plan) == "ready"


@pytest.mark.parametrize(
    "report",
    [
        RetellReport(retell="没记住", confusions=[{"note": "人物关系没讲清"}], passed=False),
        RetellReport(retell="没记住", reasons=["没有交代目标"], passed=False),
        RetellReport(retell="没记住", confusions=[{"note": "跳接", "quote": "摔门"}], passed=False),
    ],
)
def test_retell_failure_is_l1(report: RetellReport) -> None:
    plan = quality_gate.mark_retell(_voiced(), passed=False, report=report)
    assert _codes(plan) == ["quality_retell_failed"]
    row = _rows(plan)[0]
    assert row["dimension"] == "Q2"
    assert row["fix_hint"]
    assert grade(plan) == "needs_review"
    assert _codes(quality_gate.mark_retell(plan, passed=True)) == []


def test_retell_untested_when_enabled_without_report() -> None:
    plan = quality_gate.mark_retell_run(_voiced(), report=None, enabled=True)
    assert _codes(plan) == ["quality_retell_untested"]
    assert quality_gate.state_of_defects(plan.defects) == "untested"
    assert _codes(quality_gate.mark_retell_run(_voiced(), report=None, enabled=False)) == []


@pytest.mark.parametrize(
    "rule_id",
    ["COPY_INCREMENT_LOW", "W9_INCREMENT_THIN", "SCRIPT_INCREMENT_GAP"],
)
def test_increment_failure(rule_id: str) -> None:
    base = _voiced()
    base.defects = [
        {
            "target": "copy",
            "rule_id": rule_id,
            "layer": "copy",
            "severity": "soft",
            "message": "太薄",
        }
    ]
    plan = quality_gate.apply(base, score_dims={"hook_power": 8.0})
    assert "quality_increment_failed" in _codes(plan)
    row = next(row for row in _rows(plan) if row["reason_code"] == "quality_increment_failed")
    assert row["dimension"] == "Q3"


@pytest.mark.parametrize("cut", [1.0, 2.5, 4.0])
def test_original_segment_cut_mid_sentence(cut: float) -> None:
    base = _voiced()
    base.timeline = [
        TimelineSegment(episode_id="ep1", start=cut, end=6.0, audio="original"),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=0.0, end=5.0, text="总裁推门进来，全场瞬间安静")],
        )
    }
    plan = quality_gate.apply(base, material=material, score_dims={"hook_power": 9.0})
    assert "quality_original_incomplete" in _codes(plan)
    row = next(row for row in _rows(plan) if row["reason_code"] == "quality_original_incomplete")
    assert row["dimension"] == "Q4"
    assert row["evidence"]


def test_contiguous_original_split_is_not_mid_sentence_cut() -> None:
    """同一源时间轴被拆成两个相邻原声段时，渲染仍连续，不能报半句。"""
    base = _voiced()
    base.timeline = [
        TimelineSegment(episode_id="ep1", start=34.75, end=36.033, audio="original"),
        TimelineSegment(episode_id="ep1", start=36.033, end=39.0, audio="original"),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=35.5, end=37.5, text="今天一定给您打好地基")],
        )
    }
    plan = quality_gate.apply(base, material=material, score_dims={"hook_power": 9.0})
    assert "quality_original_incomplete" not in _codes(plan)


def test_voiceover_boundary_keeps_source_bed_continuous() -> None:
    """切到旁白/压底段时，原片声床仍在混音链路中，不是硬切半句。"""
    base = _voiced()
    base.timeline = [
        TimelineSegment(episode_id="ep1", start=65.25, end=69.056, audio="original"),
        TimelineSegment(
            episode_id="ep1",
            start=69.056,
            end=71.167,
            audio="narration",
            narration_id="cross-3",
        ),
        TimelineSegment(episode_id="ep1", start=71.167, end=77.605, audio="original"),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=68.725, end=77.605, text="爸救我，救我！")],
        )
    }
    plan = quality_gate.apply(base, material=material, score_dims={"hook_power": 9.0})
    assert "quality_original_incomplete" not in _codes(plan)


def test_episode_jump_inside_dialogue_still_flags_cut() -> None:
    base = _voiced()
    base.timeline = [
        TimelineSegment(episode_id="ep1", start=1.0, end=3.0, audio="original"),
        TimelineSegment(episode_id="ep2", start=3.0, end=6.0, audio="original"),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[AsrSegment(start=0.0, end=5.0, text="总裁推门进来，全场瞬间安静")],
        ),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    plan = quality_gate.apply(base, material=material, score_dims={"hook_power": 9.0})
    assert "quality_original_incomplete" in _codes(plan)


@pytest.mark.parametrize(
    "ending",
    ["今天就讲到这里。", "总的来说，他赢了。", "希望大家喜欢这部剧。"],
)
def test_summary_ending_fails(ending: str) -> None:
    plan = quality_gate.apply(_voiced(ending), score_dims={"hook_power": 8.0})
    assert _codes(plan) == ["quality_ending_failed"]
    assert _rows(plan)[0]["dimension"] == "Q5"


def test_cta_ending_passes() -> None:
    plan = quality_gate.apply(_voiced("后面更狠——点进去看全集"), score_dims={"hook_power": 8.0})
    assert _codes(plan) == []


def test_rhythm_stagnant_is_q5_advisory() -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="n1"
            ),
            TimelineSegment(episode_id="ep1", start=3.0, end=53.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=53.0, end=56.0, audio="ducked", narration_id="n2"
            ),
        ],
        narration_texts=[
            NarrationText(id="n1", text="总裁忽然摔门，她抬头冷笑。"),
            NarrationText(id="n2", text="后面更狠——点进去看全集。"),
        ],
    )
    out = quality_gate.apply(plan, score_dims={"hook_power": 8.0})
    row = next(r for r in _rows(out) if r["reason_code"] == "quality_rhythm_stagnant")
    assert row["dimension"] == "Q5"
    assert row["quality_level"] == "L2"
    assert "50s" in str(row["evidence"])
    assert quality_gate.state_of_defects(out.defects) == "pass"


def test_dense_original_dialogue_is_not_rhythm_gap() -> None:
    segments = [
        TimelineSegment(
            episode_id="ep1",
            start=0.0,
            end=3.0,
            audio="ducked",
            narration_id="n1",
        )
    ]
    segments.extend(
        TimelineSegment(
            episode_id="ep1",
            start=3.0 + index * 3.0,
            end=6.0 + index * 3.0,
            audio="original",
            subtitle_text=f"第{index + 1}句推进剧情的对白",
        )
        for index in range(20)
    )
    plan = PlanData(
        mode="full_narration",
        timeline=segments,
        narration_texts=[NarrationText(id="n1", text="总裁忽然摔门，她抬头冷笑。")],
    )
    out = quality_gate.apply(plan, score_dims={"hook_power": 8.0})
    assert "quality_rhythm_stagnant" not in _codes(out)


def test_original_dialogue_from_asr_is_not_rhythm_gap_without_subtitle_snapshot() -> None:
    """片头长原声窗可能不回填 subtitle_text；节奏门必须回查 ASR，而不是把对白当空窗。"""
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="narration", narration_id="n1"
            ),
            TimelineSegment(episode_id="ep1", start=3.0, end=53.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=53.0, end=56.0, audio="narration", narration_id="n2"
            ),
        ],
        narration_texts=[
            NarrationText(id="n1", text="她举着孕检单走进婚礼现场。"),
            NarrationText(id="n2", text="后面更狠，点进去看全集。"),
        ],
    )
    material = {
        "ep1": SimpleNamespace(
            asr=[AsrSegment(start=4.0, end=12.0, text="这婚我离定了，孩子我自己养。")]
        )
    }

    out = quality_gate.apply(plan, material=material, score_dims={"hook_power": 8.0})

    assert "quality_rhythm_stagnant" not in _codes(out)


def test_unrelated_asr_does_not_fill_rhythm_gap() -> None:
    plan = PlanData(
        mode="intro_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="narration", narration_id="n1"
            ),
            TimelineSegment(episode_id="ep1", start=3.0, end=53.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=53.0, end=56.0, audio="narration", narration_id="n2"
            ),
        ],
        narration_texts=[
            NarrationText(id="n1", text="她举着孕检单走进婚礼现场。"),
            NarrationText(id="n2", text="后面更狠，点进去看全集。"),
        ],
    )
    material = {
        "ep1": SimpleNamespace(
            asr=[AsrSegment(start=300.0, end=308.0, text="这段对白不在当前时间窗。")]
        )
    }

    out = quality_gate.apply(plan, material=material, score_dims={"hook_power": 8.0})

    assert "quality_rhythm_stagnant" in _codes(out)


def test_long_story_missing_all_intros() -> None:
    plan = PlanData(
        mode="long_story",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0.0, end=3.0, audio="original"),
            TimelineSegment(episode_id="ep2", start=3.0, end=6.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="n1", text="冲突继续升级，他不再退让。")],
    )
    material = {
        "ep1": EpisodeMaterial(number=1, asr=[]),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    out = quality_gate.apply(plan, material=material, score_dims={"hook_power": 8.0})
    assert "quality_long_intro_missing" in _codes(out)
    assert len(_rows(out)[0]["evidence"]) == 2


def test_long_story_missing_intro_without_material() -> None:
    plan = PlanData(
        mode="long_story",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0.0, end=3.0, audio="original"),
            TimelineSegment(episode_id="ep2", start=3.0, end=6.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="long1-intro", text="上集他刚被赶出家门。")],
    )
    out = quality_gate.apply(plan, material=None, score_dims={"hook_power": 8.0})
    assert "quality_long_intro_missing" in _codes(out)
    row = next(row for row in _rows(out) if row["reason_code"] == "quality_long_intro_missing")
    assert any("1/2" in str(item) for item in row["evidence"])


def test_long_story_missing_intro() -> None:
    plan = PlanData(
        mode="long_story",
        timeline=[
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=3.0,
                audio="ducked",
                narration_id="long1-intro",
            ),
            TimelineSegment(
                episode_id="ep2",
                start=3.0,
                end=6.0,
                audio="ducked",
                narration_id="n2",
            ),
        ],
        narration_texts=[
            NarrationText(id="long1-intro", text="上集他刚被赶出家门。"),
            NarrationText(id="n2", text="这一集他带着律师回来。"),
        ],
    )
    material = {
        "ep1": EpisodeMaterial(number=1, asr=[]),
        "ep2": EpisodeMaterial(number=2, asr=[]),
    }
    out = quality_gate.apply(plan, material=material, score_dims={"hook_power": 8.0})
    assert "quality_long_intro_missing" in _codes(out)
    row = next(row for row in _rows(out) if row["reason_code"] == "quality_long_intro_missing")
    assert row["dimension"] == "Q2"
    assert any("第 2 集" in str(item) for item in row["evidence"])


@pytest.mark.parametrize(
    "rules",
    [
        ["MODE_DUAL_NO_EVIDENCE"],
        ["MODE_DUAL_NOT_DUCKED"],
        ["MODE_DUAL_NO_EVIDENCE", "MODE_DUAL_NOT_DUCKED"],
    ],
)
def test_mode_structure_failure_promoted(rules: list[str]) -> None:
    plan = PlanData(mode="dual_host_chat")
    plan.defects = [
        {
            "target": "mode",
            "rule_id": rule,
            "layer": "structure",
            "severity": "soft",
            "message": rule,
        }
        for rule in rules
    ]
    out = quality_gate.apply(plan)
    assert _codes(out) == ["quality_mode_structure"]
    assert _rows(out)[0]["dimension"] == "Q4"


@pytest.mark.parametrize(
    ("rule_id", "dimension"),
    [
        ("MODE_LONG_NO_ORIGINAL", "Q4"),
        ("MODE_LONG_NO_CLOSING_HOOK", "Q5"),
    ],
)
def test_long_story_structure_rules_are_l1(rule_id: str, dimension: str) -> None:
    """长剧情每集有原声、集尾留钩从 L2 升为 L1 质量门。"""
    plan = PlanData(mode="long_story")
    plan.defects = [
        {
            "target": "mode",
            "rule_id": rule_id,
            "layer": "structure",
            "severity": "soft",
            "message": rule_id,
        }
    ]
    out = quality_gate.apply(plan)
    assert _codes(out) == ["quality_mode_structure"]
    row = _rows(out)[0]
    assert row["quality_level"] == "L1"
    assert row["dimension"] == dimension


def test_l2_only_keeps_pass() -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")],
    )
    plan.defects = [
        {
            "target": "mode",
            "rule_id": "MODE_ORDER_INVERTED",
            "layer": "structure",
            "severity": "soft",
            "message": "顺序倒置",
        }
    ]
    out = quality_gate.apply(plan)
    rows = _rows(out)
    assert rows and all(row["quality_level"] == "L2" for row in rows)
    assert quality_gate.state_of_defects(out.defects) == "pass"
    assert grade(out) == "ready"


@pytest.mark.parametrize(
    "rule_id",
    ["COPY_FABRICATION_NAME", "FUND_FABRICATION_EVENT", "SCRIPT_FABRICATION_PERSON"],
)
def test_fabrication_rule_is_l1(rule_id: str) -> None:
    base = _voiced()
    base.defects = [
        {
            "target": "copy",
            "rule_id": rule_id,
            "layer": "copy",
            "severity": "soft",
            "message": "编造",
        }
    ]
    plan = quality_gate.apply(base, score_dims={"hook_power": 8.0})
    assert "quality_fabrication" in _codes(plan)
    row = next(row for row in _rows(plan) if row["reason_code"] == "quality_fabrication")
    assert row["dimension"] == "Q2"


def test_fail_beats_untested_priority() -> None:
    plan = _voiced()
    plan = quality_gate.mark_retell(plan, passed=None)
    plan = quality_gate.mark_retell(
        plan, passed=False, report=SimpleNamespace(confusions=[], reasons=[])
    )
    plan = quality_gate.apply(plan, score_dims=None)
    assert quality_gate.state_of_defects(plan.defects) == "fail"


def test_apply_is_idempotent() -> None:
    once = quality_gate.apply(_voiced(), score_dims={"hook_power": 5.0})
    twice = quality_gate.apply(once, score_dims={"hook_power": 5.0})
    assert once.defects == twice.defects


def test_grade_three_states() -> None:
    clean = _voiced()
    clean.defects = []
    assert grade(clean) == "ready"

    l2 = _voiced()
    l2.defects = [
        {
            "target": "quality",
            "rule_id": "MODE_ORDER_INVERTED",
            "reason_code": "MODE_ORDER_INVERTED",
            "quality_level": "L2",
            "message": "建议",
        }
    ]
    assert grade(l2) == "ready"

    held = _voiced()
    held.defects = [
        {
            "target": "quality",
            "rule_id": "quality_hook_failed",
            "reason_code": "quality_hook_failed",
            "quality_level": "L1",
            "message": "钩子不足",
        }
    ]
    assert grade(held) == "needs_review"

    draft = PlanData(mode="full_narration", timeline=[], defects=held.defects)
    assert grade(draft) == "draft"


def test_template_quality_snapshot_overrides_hook_and_l2_off() -> None:
    plan = _voiced()
    plan.template_policy = {"quality": {"hook_min_power": 8.5}}
    out = quality_gate.apply(plan, score_dims={"hook_power": 8.0})
    assert _codes(out) == ["quality_hook_failed"]
    assert "8.5" in str(_rows(out)[0]["message"])


def test_final_copy_replaces_stale_dialogue_text_warnings() -> None:
    stale_rules = [
        "STRUCT_HOOK_ANCHOR",
        "FUND_PERSON_CONSISTENT",
        "NARR_SUSPENSE_QUOTA",
        "NARR_EMOTION_BEAT",
    ]
    defects = [
        {
            "target": "script",
            "rule_id": rule_id,
            "layer": "fund_full",
            "severity": "soft",
            "message": f"初稿阶段的 {rule_id} 提示",
        }
        for rule_id in stale_rules
    ]
    defects.append(
        {
            "target": "script",
            "rule_id": "STRUCT_EPISODE_JUMP",
            "layer": "structure",
            "severity": "soft",
            "message": "跨集跳集需人工确认",
        }
    )
    plan = _voiced(
        "他下令往坑里浇水泥，坑底喊救命的，是他亲女儿。",
        mode="dialogue_narration",
    ).model_copy(
        update={
            "narration_texts": [
                NarrationText(
                    id="n0",
                    text="他下令往坑里浇水泥，坑底喊救命的，是他亲女儿。",
                ),
                NarrationText(
                    id="n1",
                    text="陈岩说：我今天早上之前没见过你女儿，怎么伪造？",
                ),
                NarrationText(
                    id="n2",
                    text="三百万违约金压下来，他指着陈岩：误了工期，这钱你掏？",
                ),
            ],
            "defects": defects,
        }
    )

    out = quality_gate.finalize(plan)
    script_rules = {
        str(row.get("rule_id"))
        for row in out.defects
        if row.get("target") == "script"
    }

    assert "STRUCT_EPISODE_JUMP" in script_rules
    assert not (script_rules & set(stale_rules))


def test_final_copy_refresh_replaces_phrase_rule_and_keeps_empty_diagnosis() -> None:
    phrase_row = {
        "target": "script",
        "rule_id": "NARR_PHRASE_MONOTONY",
        "layer": "fund_full",
        "severity": "soft",
        "message": "旧稿句式雷同",
    }
    plan = _voiced(mode="cross_narration").model_copy(
        update={
            "narration_texts": [
                NarrationText(id="n0", text="陈岩进门。"),
                NarrationText(id="n1", text="陈岩坐下。"),
                NarrationText(id="n2", text="陈岩抬头。"),
            ],
            "defects": [phrase_row],
        }
    )

    refreshed = quality_gate.reconcile_final_script_defects(plan, plan.defects)
    phrase_rows = [
        row for row in refreshed if row.get("rule_id") == "NARR_PHRASE_MONOTONY"
    ]
    assert len(phrase_rows) == 1
    assert "句式雷同" in str(phrase_rows[0].get("message"))

    empty_plan = plan.model_copy(update={"narration_texts": []})
    assert quality_gate.reconcile_final_script_defects(empty_plan, [phrase_row]) == [
        phrase_row
    ]


@pytest.mark.parametrize("bridge_mode", ["dialogue_narration", "intro_narration"])
def test_read_reconcile_hides_bridge_advisory_increment_without_db_write(
    bridge_mode: str,
) -> None:
    plan = _voiced("他下令往坑里浇水泥。", mode=bridge_mode)
    defects = [
        {
            "target": "quality",
            "rule_id": quality_gate.REASON_INCREMENT_FAILED,
            "reason_code": quality_gate.REASON_INCREMENT_FAILED,
            "quality_level": "L2",
            "message": "有效增量待加强",
        },
        {
            "target": "script",
            "rule_id": "STRUCT_EPISODE_JUMP",
            "layer": "structure",
            "severity": "soft",
            "message": "跨集跳集需确认",
        },
    ]

    visible = quality_gate.reconcile_read_defects(plan, defects)

    assert [row.get("rule_id") for row in visible] == ["STRUCT_EPISODE_JUMP"]
    assert plan.defects == []

    raw = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")],
    )
    raw.defects = [
        {
            "target": "mode",
            "rule_id": "MODE_ORDER_INVERTED",
            "layer": "structure",
            "severity": "soft",
            "message": "顺序倒置",
        }
    ]
    raw.template_policy = {"quality": {"advisory_off": ["MODE_ORDER_INVERTED"]}}
    out2 = quality_gate.apply(raw)
    assert _rows(out2) == []
    assert grade(out2) == "ready"
