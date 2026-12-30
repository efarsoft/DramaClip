"""质量门（L1）与导出准入：needs_review 默认拦，人工强制放行不得绕过 L0。"""

from __future__ import annotations

from typing import Any

import pytest

from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.flows import export_gate, quick_cut


def _plan(*, empty: bool = False) -> PlanData:
    if empty:
        return PlanData(mode="full_narration", timeline=[], narration_texts=[])
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=1.5,
                audio="ducked",
                narration_id="n1",
            )
        ],
        narration_texts=[NarrationText(id="n1", text="总裁忽然摔门，她抬头冷笑。")],
    )


def _quality(code: str, level: str = "L1") -> dict[str, Any]:
    return {
        "target": "quality",
        "rule_id": code,
        "reason_code": code,
        "layer": "quality",
        "dimension": "Q1",
        "quality_level": level,
        "severity": "hard" if level == "L1" else "soft",
        "message": code,
        "fix_hint": "重写开场",
        "evidence": ["hook_power=5"],
    }


def _row(
    plan: PlanData,
    *,
    status: str = "ready",
    defects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data = plan.model_copy(update={"defects": list(defects or [])})
    return {
        "id": "p1",
        "project_id": "proj1",
        "status": status,
        "narration_mode": plan.mode,
        "plan_data": data.model_dump(),
        "defects": list(defects or []),
    }


def test_ready_pass_plan_passes() -> None:
    export_gate.assert_renderable(_row(_plan()), _plan())


def test_needs_review_with_fail_blocks_as_quality_hold() -> None:
    row = _row(_plan(), status="needs_review", defects=[_quality("quality_hook_failed")])
    with pytest.raises(export_gate.RenderGuardRejected) as exc:
        export_gate.assert_renderable(row, _plan())
    assert exc.value.reason_code == export_gate.REASON_QUALITY_HOLD
    assert "强制导出" in str(exc.value)


def test_force_quality_hold_releases_quality_gate() -> None:
    row = _row(_plan(), status="needs_review", defects=[_quality("quality_hook_failed")])
    export_gate.assert_renderable(row, _plan(), force_quality_hold=True)


def test_untested_plan_blocked_unless_allowed() -> None:
    row = _row(_plan(), status="needs_review", defects=[_quality("quality_hook_untested")])
    with pytest.raises(export_gate.RenderGuardRejected) as exc:
        export_gate.assert_renderable(row, _plan())
    assert exc.value.reason_code == export_gate.REASON_QUALITY_HOLD
    export_gate.assert_renderable(row, _plan(), allow_untested_quality=True)
    export_gate.assert_renderable(row, _plan(), force_quality_hold=True)


def test_allow_untested_does_not_release_fail() -> None:
    row = _row(_plan(), status="needs_review", defects=[_quality("quality_hook_failed")])
    with pytest.raises(export_gate.RenderGuardRejected) as exc:
        export_gate.assert_renderable(row, _plan(), allow_untested_quality=True)
    assert exc.value.reason_code == export_gate.REASON_QUALITY_HOLD


def test_ready_status_with_fail_defects_still_blocked() -> None:
    row = _row(_plan(), status="ready", defects=[_quality("quality_ending_failed")])
    with pytest.raises(export_gate.RenderGuardRejected):
        export_gate.assert_renderable(row, _plan())
    export_gate.assert_renderable(row, _plan(), force_quality_hold=True)


def test_l0_draft_cannot_be_bypassed_by_force() -> None:
    row = _row(_plan(), status="draft", defects=[_quality("quality_hook_failed")])
    with pytest.raises(export_gate.RenderGuardRejected) as exc:
        export_gate.assert_renderable(row, _plan(), force_quality_hold=True)
    assert exc.value.reason_code == export_gate.REASON_PLAN_NOT_READY


def test_l0_empty_timeline_cannot_be_bypassed_by_force() -> None:
    plan = _plan(empty=True)
    row = _row(plan, status="needs_review", defects=[_quality("quality_hook_untested")])
    with pytest.raises(export_gate.RenderGuardRejected) as exc:
        export_gate.assert_renderable(row, plan, force_quality_hold=True)
    assert exc.value.reason_code == export_gate.REASON_EMPTY_TIMELINE


def test_quick_cut_rejects_needs_review_with_quality_hold() -> None:
    plan = _plan()
    row = _row(plan, status="needs_review", defects=[_quality("quality_hook_failed")])
    verdict = quick_cut.classify_plan(row)
    assert verdict["exportable"] is False
    assert verdict["reason_code"] == export_gate.REASON_QUALITY_HOLD


def test_quick_cut_allows_untested_only_when_flag_on() -> None:
    plan = _plan()
    row = _row(plan, status="needs_review", defects=[_quality("quality_hook_untested")])
    assert quick_cut.classify_plan(row)["exportable"] is False
    assert quick_cut.classify_plan(row, allow_untested_quality=True)["exportable"] is True
    fail_row = _row(plan, status="needs_review", defects=[_quality("quality_hook_failed")])
    assert quick_cut.classify_plan(fail_row, allow_untested_quality=True)["exportable"] is False


def test_score_unavailable_fails_open_without_flag() -> None:
    """评分调用失败（score_unavailable）默认放行；never-scored（hook_untested）仍拦。"""
    row = _row(_plan(), status="needs_review", defects=[_quality("quality_score_unavailable")])
    export_gate.assert_renderable(row, _plan())  # 不传 allow_untested_quality 也放行
    assert quick_cut.classify_plan(row)["exportable"] is True
    # 与 fail 混合时仍按 fail 拦
    mixed = _row(
        _plan(),
        status="needs_review",
        defects=[_quality("quality_score_unavailable"), _quality("quality_hook_failed")],
    )
    with pytest.raises(export_gate.RenderGuardRejected):
        export_gate.assert_renderable(mixed, _plan())


def test_mark_score_unavailable_turns_untested_into_fail_open() -> None:
    from dramaclip.engines.narration import quality_gate

    plan = _plan().model_copy(update={"defects": [dict(_quality("quality_hook_untested"))]})
    marked = quality_gate.mark_score_unavailable(plan)
    assert quality_gate.state_of(marked.defects) == "untested"
    reasons = quality_gate.reasons_of(marked.defects)
    assert quality_gate.REASON_SCORE_UNAVAILABLE in reasons
    assert "quality_hook_untested" not in reasons
    row = _row(marked, status="needs_review", defects=list(marked.defects))
    export_gate.assert_renderable(row, marked)  # fail-open
