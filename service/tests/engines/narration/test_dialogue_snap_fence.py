"""原声窗句界吸附的让位栅栏：默认只认原声窗，剧情解说链要把旁白窗也算上。

真机 2026-12-10（业主报）：剧情解说方案被判「内段区间重叠（20.5-22.5s 与 22s 起）」
→ draft 出不了片。成因是强拍后的原声呼吸窗止点切在句中，吸附把它「收进整句」延到
22.5，而下一句旁白窗 22.0 就起——旁白窗不在栅栏里，延长的窗尾直接压上去。
"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import EpisodeMaterial
from dramaclip.engines.narration.models import TimelineSegment
from dramaclip.engines.narration.modes import snap_windows_to_dialogue

_EP = "ep1"


def _material() -> dict[str, EpisodeMaterial]:
    # 一句台词 20.5-22.5：呼吸窗止点 22.0 正好切在句中
    return {
        _EP: EpisodeMaterial(
            number=12,
            asr=[AsrSegment(start=20.5, end=22.5, text="你运气太好了")],
        )
    }


def _timeline() -> list[TimelineSegment]:
    return [
        TimelineSegment(
            episode_id=_EP, start=13.5, end=20.5, audio="narration",
            subtitle_text="强拍旁白", narration_id="n2",
        ),
        TimelineSegment(episode_id=_EP, start=20.5, end=22.0, audio="original"),
        TimelineSegment(
            episode_id=_EP, start=22.0, end=28.5, audio="narration",
            subtitle_text="下一句旁白", narration_id="n3",
        ),
    ]


def _overlaps(timeline: list[TimelineSegment]) -> bool:
    return any(
        timeline[i].end > timeline[i + 1].start + 1e-6
        for i in range(len(timeline) - 1)
    )


def test_narration_window_is_not_a_fence_by_default() -> None:
    """默认（cross/intro 的旁白占位窗渲染期重铺）：占位不是真窗，不当栅栏。

    这条纪律是 2026-10-27 真机对拍抓回的——cross 桥段占位在空隙里，假栅栏会挡住
    「收进整句」。默认行为必须保持原样。
    """
    out = snap_windows_to_dialogue(_timeline(), _material())
    assert (out[1].start, out[1].end) == (20.5, 22.5), "默认仍收进整句"
    assert _overlaps(out)


def test_fence_all_keeps_breath_window_clear_of_next_narration() -> None:
    """fence_all=True：呼吸窗不得压到下一句旁白的起点上（真机 2026-12-10 立案）。

    句尾 22.5 撞旁白起点 22.0，退到句前又会吃掉整窗（20.5 == 窗起）→ 两侧都让不动，
    保持原值：吸附是增强不是义务，方案不能因此变成 draft。
    """
    out = snap_windows_to_dialogue(_timeline(), _material(), fence_all=True)
    assert (out[1].start, out[1].end) == (20.5, 22.0)
    assert not _overlaps(out), "剧情解说链的段区间不得重叠"


def test_fence_all_still_snaps_when_narration_leaves_room() -> None:
    """旁白窗没挡住时，fence_all 不削弱吸附：照旧收进整句。"""
    timeline = _timeline()
    timeline[2] = timeline[2].model_copy(update={"start": 23.0})
    out = snap_windows_to_dialogue(timeline, _material(), fence_all=True)
    assert (out[1].start, out[1].end) == (20.5, 22.5)
    assert not _overlaps(out)


def test_fence_all_also_guards_the_opening_boundary() -> None:
    """起点切句同样受栅栏约束：不得退到上一句旁白的止点之前。"""
    material = {
        _EP: EpisodeMaterial(
            number=12,
            asr=[AsrSegment(start=20.0, end=22.5, text="一句跨过两窗的台词")],
        )
    }
    timeline = [
        TimelineSegment(
            episode_id=_EP, start=13.5, end=20.4, audio="narration",
            subtitle_text="上一句旁白", narration_id="n2",
        ),
        TimelineSegment(episode_id=_EP, start=20.5, end=25.0, audio="original"),
    ]
    out = snap_windows_to_dialogue(timeline, material, fence_all=True)
    assert out[1].start >= out[0].end, "退到句首不得越过上一句旁白的止点"
    assert not _overlaps(out)
