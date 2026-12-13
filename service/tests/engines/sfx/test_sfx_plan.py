"""转场音效的事件规划（0.2.8 E2）：三个位置、防叠、离片尾丢弃。

纯函数层，全部用坐标断言：这三个位置一旦算错，成片里就是「在别处响了一声」，
比完全不加音效更难忍。
"""

from __future__ import annotations

import pytest

from dramaclip.engines.sfx import plan as plan_mod


def _kinds(events: list[plan_mod.SfxEvent]) -> list[str]:
    return [event.kind for event in events]


def test_three_positions_in_time_order() -> None:
    events = plan_mod.plan_events([0.0, 10.0, 20.0, 30.0], [12.0], 40.0)
    assert _kinds(events) == ["open", "cue", "cta"]
    assert [event.at_s for event in events] == pytest.approx([0.15, 12.0, 30.0])


def test_no_cues_means_only_open_and_cta() -> None:
    events = plan_mod.plan_events([0.0, 15.0, 30.0], [], 40.0)
    assert _kinds(events) == ["open", "cta"]


def test_cta_wins_over_a_cue_at_the_same_second() -> None:
    """末段起点同时是 cue 切换点：留 CTA（金句那声「叮」是设计意图）。"""
    events = plan_mod.plan_events([0.0, 10.0, 20.0], [20.0], 30.0)
    assert _kinds(events) == ["open", "cta"]
    assert events[-1].at_s == pytest.approx(20.0)


def test_events_closer_than_the_min_gap_are_dropped() -> None:
    # 0.6s 处的 cue 离开场太近，响起来会和 whoosh 叠成一团
    events = plan_mod.plan_events([0.0, 40.0], [0.6, 20.0], 50.0)
    assert [event.at_s for event in events] == pytest.approx([0.15, 20.0, 40.0])


def test_events_too_close_to_the_tail_are_dropped() -> None:
    events = plan_mod.plan_events([0.0, 9.8], [], 10.0)
    assert _kinds(events) == ["open"], "离片尾 0.2s 的 CTA 会被切一半"


def test_single_segment_plan_still_gets_open_and_cta() -> None:
    events = plan_mod.plan_events([0.0], [], 20.0)
    assert _kinds(events) == ["open"], "只有一段时 CTA 与开场重合，只留开场"
