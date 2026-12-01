"""engines.narration.modes_w8：全片解说编排。"""

from __future__ import annotations

from dramaclip.engines.narration.casting import stamp
from dramaclip.engines.narration.models import StrategySpec
from dramaclip.engines.narration.modes_w8 import build_full
from dramaclip.engines.semantic.models import ConflictScore
from tests.engines.narration.conftest import assert_slots_paired

_STRATEGY = StrategySpec()


def _scenes() -> list[ConflictScore]:
    return [
        ConflictScore(scene_index=index, start=index * 12.0, end=index * 12.0 + 10.0, score=score)
        for index, score in enumerate([60, 85, 45, 90, 55, 75, 40, 95, 50, 65])
    ]


def test_full_covers_timeline_with_ducked_audio() -> None:
    plan = build_full(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    assert plan.mode == "full_narration"
    assert all(segment.audio == "ducked" for segment in plan.timeline)
    starts = [segment.start for segment in plan.timeline]
    assert starts == sorted(starts), "时间线顺序"


def test_full_scene_cap_and_texts() -> None:
    plan = build_full(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    assert len(plan.timeline) <= 8
    assert_slots_paired(plan, "full_narration")


def test_full_slot_briefs_follow_narrative_position() -> None:
    """八个槽位按叙事角色分工，不再让六段都抢「最狠信息点」。"""
    plan = build_full(stamp([(1, "ep1", _scenes())]), _STRATEGY)
    roles = [text.role for text in plan.narration_texts]
    assert roles == [
        "身份与目标",
        "压力",
        "交易",
        "反转",
        "后果",
        "推进",
        "悬念",
        "收尾引导",
    ]
    texts = plan.narration_texts
    assert "谁是主角" in texts[0].brief
    assert "钱/物" in texts[2].brief
    assert "还悬着什么" in texts[-2].brief
    assert "看全集" in texts[-1].brief


def test_full_short_plan_keeps_suspense_slot() -> None:
    """只有三槽时保留收尾前的悬念槽，不把中间塞成泛推进。"""
    plan = build_full(stamp([(1, "ep1", _scenes()[:3])]), _STRATEGY)
    assert [text.role for text in plan.narration_texts] == [
        "身份与目标",
        "悬念",
        "收尾引导",
    ]


def test_full_empty_scenes() -> None:
    plan = build_full([], _STRATEGY)
    assert plan.timeline == []
