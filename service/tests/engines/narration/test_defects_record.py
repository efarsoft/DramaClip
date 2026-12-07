"""A1 缺陷快照：审查未过项按统一形状随方案走，pass 项不占地方。"""

from __future__ import annotations

from dramaclip.engines.narration import copywriter, script_driver
from dramaclip.engines.narration.findings import Finding, ReviewReport
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.engines.narration.scriptwriter import Script, ScriptSegment


def test_defect_rows_keep_only_failed_rules() -> None:
    report = ReviewReport(
        target="copy",
        findings=[
            Finding("PASS_RULE", "copy", "hard", True, "过了"),
            Finding("FAIL_RULE", "copy", "soft", False, "没过", location="lines"),
        ],
    )
    rows = report.defect_rows()
    assert [row["rule_id"] for row in rows] == ["FAIL_RULE"]
    assert rows[0]["target"] == "copy"
    assert rows[0]["severity"] == "soft"


def test_copy_defects_attach_to_plan_but_stay_out_of_plan_data() -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=10.0, narration_id="n1")],
        narration_texts=[NarrationText(id="n1", text="这镜头真让人尴尬。")],
    )
    out = copywriter._attach_copy_defects(plan)
    assert any(row["rule_id"] == "COPY_NO_METANARRATIVE" for row in out.defects)
    assert "defects" not in out.model_dump(), "缺陷快照落独立列，不重复进 plan_data"


def test_long_copy_does_not_create_length_defect() -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=10.0, narration_id="n1")],
        narration_texts=[NarrationText(id="n1", text="长" * 200)],
    )
    out = copywriter._attach_copy_defects(plan)
    assert all(row["rule_id"] != "COPY_LINE_CAP" for row in out.defects)


def test_script_defects_attach_final_report() -> None:
    script = Script(
        hook="她当众撕了婚书。",
        segments=[
            ScriptSegment(episode=1, start=0.0, end=5.0, text="第一段。"),
            ScriptSegment(episode=1, start=5.0, end=10.0, text="第二段。"),
            ScriptSegment(episode=1, start=10.0, end=15.0, text="第三段。"),
        ],
        cta="点击左下角看全集。",
    )
    plan = PlanData(mode="dialogue_narration")
    out = script_driver._attach_defects(
        plan,
        script,
        [{"number": 1, "duration": 15.0, "segments": [{"start": 0.0, "end": 15.0, "text": ""}]}],
        {},
    )
    assert isinstance(out.defects, list)
    for row in out.defects:
        assert set(row) == {
            "target", "rule_id", "layer", "severity", "location",
            "message", "fix_hint", "needs_human",
        }
