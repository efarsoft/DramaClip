"""模板差分：改模板任一可编辑维度，都要在解析结果/规划输入/质量门上可观察。"""

from __future__ import annotations

from dramaclip.engines.narration import mode_templates, quality_gate
from dramaclip.engines.narration.long_story import window_width
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment

SETTINGS = mode_templates.SETTINGS_KEY


def _resolve_created(table: object, spec_id: str):
    return mode_templates.resolve(
        spec_id, {SETTINGS: mode_templates.dump(table)}  # type: ignore[arg-type]
    )


def test_template_policy_override_changes_planning_layer() -> None:
    table, spec = mode_templates.create(
        {},
        base="long_story",
        label="长剧情·五集",
        policy={"narration.cost.long_max_episodes": "5"},
    )
    base_layer = mode_templates.resolve("long_story", {}).layer({})
    templated_layer = _resolve_created(table, spec.id).layer({})
    assert window_width(base_layer) == 3
    assert window_width(templated_layer) == 5


def test_template_quality_override_changes_quality_gate_result() -> None:
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=3.0, audio="ducked", narration_id="n1"
            )
        ],
        narration_texts=[NarrationText(id="n1", text="总裁摔门，她抬头冷笑。")],
    )
    base = quality_gate.apply(plan, score_dims={"hook_power": 8.0})
    assert "quality_hook_failed" not in [d.get("reason_code") for d in base.defects]
    plan.template_policy = {"quality": {"hook_min_power": 8.5}}
    strict = quality_gate.apply(plan, score_dims={"hook_power": 8.0})
    assert "quality_hook_failed" in [d.get("reason_code") for d in strict.defects]


def test_template_snapshot_differs_from_base_and_survives_roundtrip() -> None:
    table, spec = mode_templates.create(
        {},
        base="long_story",
        label="长剧情·四集",
        briefs={"brief.long_intro_first": "一句话抛局面"},
        policy={"narration.cost.long_max_episodes": "4"},
        quality={"hook_min_power": 7.5},
    )
    resolved = _resolve_created(table, spec.id)
    snap = resolved.snapshot()
    base_snap = mode_templates.resolve("long_story", {}).snapshot()
    assert snap != base_snap
    assert snap["prompts"] != base_snap["prompts"]
    assert snap["policy_overrides"] == {"narration.cost.long_max_episodes": "4"}
    assert snap["quality"] == {"hook_min_power": 7.5}
    restored = mode_templates.ResolvedTemplate.from_snapshot(snap)
    assert restored is not None and restored.snapshot() == snap
