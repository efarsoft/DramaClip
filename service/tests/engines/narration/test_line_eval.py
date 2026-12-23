"""纯原片差异度评估（line_eval）：回归看板/脚本的读数口径。"""

from __future__ import annotations

from dramaclip.engines.narration.line_eval import evaluate_batch, format_report
from dramaclip.engines.narration.models import PlanData, StoryBeat, Storyline, TimelineSegment


def _seg(episode_id: str, start: float, end: float) -> TimelineSegment:
    return TimelineSegment(episode_id=episode_id, start=start, end=end, audio="original")


def _plan(segments: list[tuple[str, float, float]], promo: str, quote: str) -> PlanData:
    return PlanData(
        mode="raw_clip",
        promo_task=promo,  # type: ignore[arg-type]
        timeline=[_seg(*item) for item in segments],
        storyline=Storyline(
            beats=[StoryBeat(episode=1, quote=quote)],
            climax=StoryBeat(episode=2, quote=quote),
            ending=StoryBeat(episode=2, quote=quote),
        ),
    )


def test_same_timeline_batch_is_flagged_as_same_edit() -> None:
    a = _plan([("ep1", 0, 6), ("ep2", 10, 16)], "pull_new", "她把药方藏进袖口")
    b = _plan([("ep1", 0, 6), ("ep2", 10, 16)], "retain", "她把药方藏进袖口")
    result = evaluate_batch([("方案A", a), ("方案B", b)])
    assert result.ok is False, "逐秒同片的批次必须红灯"
    assert result.distinct_timelines == 1
    pair = result.pairs[0]
    assert pair.same_edit is True
    assert pair.timeline_overlap == 1.0
    assert pair.scene_overlap == 1.0
    assert pair.shared_anchors, "同一条故事线互为锚点撞车"
    assert not result.anchor_crashes == ()
    report = format_report("测试批", result)
    assert "逐秒同片" in report and "锚点撞车" in report


def test_three_forms_with_different_edits_pass() -> None:
    pull = _plan([("ep2", 10, 16), ("ep1", 0, 6), ("ep2", 20, 26)], "pull_new", "爆点句")
    follow = _plan([("ep1", 0, 6), ("ep2", 10, 16), ("ep2", 20, 26)], "follow_next", "爆点句")
    retain = _plan([("ep2", 10, 16), ("ep1", 0, 6)], "retain", "另一条线")
    result = evaluate_batch([("投流", pull), ("钩子", follow), ("回顾", retain)])
    assert result.ok is True
    assert result.distinct_timelines == 3
    assert 0.0 <= result.max_timeline_overlap <= 1.0
    assert len(result.pairs) == 3
    # 三条里投流和回顾的爆点窗相同：锚点撞车照报但不判死
    assert all("爆点句" in "".join(pair.shared_anchors) for pair in result.anchor_crashes)
    summary = {item.name: item.promo_task for item in result.plans}
    assert summary == {"投流": "pull_new", "钩子": "follow_next", "回顾": "retain"}