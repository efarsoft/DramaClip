"""集尾避让（S3）：旁白占位窗不许越出集尾。

判据（方案 §5.1）：跨集旁白窗数 = 0、集尾弃段数 = 0。三条出口按优先级排队——
整体前移（改锚，只换画面不丢话）→ 截尾 → 弃段。
"""

from __future__ import annotations

from dramaclip.engines.narration.layout import fit_tail_windows
from dramaclip.engines.narration.models import TimelineSegment


def _seg(start: float, end: float, audio: str = "narration", nid: str = "n1") -> TimelineSegment:
    return TimelineSegment(
        episode_id="ep1",
        start=start,
        end=end,
        audio=audio,
        narration_id=nid if audio != "original" else None,
    )


def test_tail_window_shifts_back_instead_of_being_dropped() -> None:
    """CTA 挂到集外（真机 103.267→105.267 / 集 103.3）→ 整体前移贴集尾。"""
    timeline = [_seg(97.5, 99.5, nid="n1"), _seg(103.267, 105.267, nid="cta-1")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 103.3}, allow_crossing=False)

    assert report == {"shifted": 1, "clamped": 0, "dropped": 0}
    assert len(fitted) == 2, "前移得下就不许丢段"
    assert fitted[1].end == 103.3
    assert fitted[1].start == 101.3
    assert fitted[1].start >= fitted[0].end, "两条旁白叠着念＝两轨抢耳"


def test_full_window_that_does_not_fit_is_clamped_to_the_tail_room() -> None:
    """集尾只剩 1.5s 而窗口 4s：不丢话也不越界，用尽集尾这点空间，留上层收短。"""
    timeline = [_seg(92.0, 94.0, nid="n1"), _seg(95.0, 99.0, nid="n2")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 96.5}, allow_crossing=False)

    assert report == {"shifted": 0, "clamped": 1, "dropped": 0}
    assert (fitted[-1].start, fitted[-1].end) == (94.0, 96.5)


def test_tail_room_below_min_keep_drops_the_slot() -> None:
    """上一条旁白咬到集尾且收不回 1s 以上：这一段没有容身之处，只能弃。"""
    timeline = [_seg(98.5, 100.0, nid="n1"), _seg(100.0, 102.0, nid="n2")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 100.3})

    assert report["dropped"] == 1
    assert [seg.narration_id for seg in fitted] == ["n1"]


def test_previous_window_gives_up_its_tail_before_a_slot_is_dropped() -> None:
    """集尾让位：末场景撑满集尾时，前一条旁白窗收回尾巴，而不是把 CTA 丢掉。

    intro 的真机形态就是这样：末场景 30→40 顶到集尾 40，CTA 只能挂在集外。
    收的是「窗口」不是「话」——文案随后按窗口预算写，留 1s 以上仍念得成句。
    """
    timeline = [_seg(30.0, 40.0, nid="intro-1"), _seg(40.0, 42.0, nid="cta-1")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 40.0})

    assert report == {"shifted": 1, "clamped": 0, "dropped": 0}
    assert (fitted[0].start, fitted[0].end) == (30.0, 38.0)
    assert (fitted[1].start, fitted[1].end) == (38.0, 40.0)


def test_original_windows_are_left_alone() -> None:
    """原声窗的窗口就是它要说的那句台词，挪了就对不上口型——不归集尾避让管。"""
    timeline = [_seg(0.0, 6.0, audio="original"), _seg(30.0, 36.0, audio="original")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 32.0})

    assert report == {"shifted": 0, "clamped": 0, "dropped": 0}
    assert [(seg.start, seg.end) for seg in fitted] == [(0.0, 6.0), (30.0, 36.0)]


def test_crossing_that_still_has_picture_is_left_for_the_renderer() -> None:
    """起点在集内、还剩 ≥1s 画面：跨集是合法的（0.2.7 裁决），交给渲染层拆两段接。"""
    timeline = [_seg(93.0, 95.0, nid="n1"), _seg(95.0, 99.0, nid="n2")]
    fitted, report = fit_tail_windows(timeline, {"ep1": 96.5}, allow_crossing=True)

    assert report == {"shifted": 0, "clamped": 0, "dropped": 0}
    assert [(seg.start, seg.end) for seg in fitted] == [(93.0, 95.0), (95.0, 99.0)]


def test_unknown_source_length_is_not_a_guess() -> None:
    """拿不到源长就不动手：猜一个集尾比不猜更危险（守卫会在回填后如实判）。"""
    timeline = [_seg(103.0, 105.0)]
    fitted, report = fit_tail_windows(timeline, {})

    assert report == {"shifted": 0, "clamped": 0, "dropped": 0}
    assert (fitted[0].start, fitted[0].end) == (103.0, 105.0)
