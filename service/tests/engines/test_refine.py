"""文本精修对齐的回归用例（纯函数，不碰模型）。"""

from __future__ import annotations

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.analysis.refine import align_replace, is_suspect


def _seg(start: float, end: float, text: str) -> AsrSegment:
    return AsrSegment(start=start, end=end, text=text)


def test_identical_hypothesis_keeps_text_and_timing() -> None:
    segs = [_seg(0.5, 2.5, "洗头不"), _seg(2.5, 3.5, "进来耍嘛")]
    out, stats = align_replace(segs, "洗头不进来耍嘛", suspect_only=False)
    assert [s.text for s in out] == ["洗头不", "进来耍嘛"]
    assert [(s.start, s.end) for s in out] == [(0.5, 2.5), (2.5, 3.5)]
    assert stats.replaced == 2
    assert stats.aligned > 0.9


def test_replaces_text_but_never_touches_timing_or_speaker() -> None:
    segs = [
        AsrSegment(start=0.5, end=2.5, text="大哥洗头不", speaker="角色A"),
        AsrSegment(start=2.5, end=3.5, text="进来耍嘛", speaker="角色B"),
    ]
    out, _ = align_replace(segs, "大哥，洗头不？进来耍嘛。", suspect_only=False)
    assert out[0].text == "大哥，洗头不？"
    assert out[1].text == "进来耍嘛。"
    assert [(s.start, s.end) for s in out] == [(0.5, 2.5), (2.5, 3.5)]
    assert [s.speaker for s in out] == ["角色A", "角色B"]


def test_unrelated_hypothesis_is_rejected_whole() -> None:
    segs = [_seg(0.0, 1.0, "我叫石头"), _seg(1.0, 2.0, "山东临沂人")]
    out, stats = align_replace(segs, "今天天气不错适合出门散步")
    assert [s.text for s in out] == ["我叫石头", "山东临沂人"]
    assert stats.replaced == 0
    assert stats.aligned < 0.6


def test_blank_hypothesis_returns_original() -> None:
    segs = [_seg(0.0, 1.0, "我叫石头")]
    out, stats = align_replace(segs, "   ")
    assert out[0].text == "我叫石头"
    assert stats.replaced == 0


def test_noise_tags_do_not_leak_into_text() -> None:
    segs = [_seg(0.0, 1.0, "我叫石头")]
    out, _ = align_replace(segs, "/sil 我叫石头 <|zh|>", suspect_only=False)
    assert "/sil" not in out[0].text
    assert "<|zh|>" not in out[0].text
    assert "我叫石头" in out[0].text


def test_single_char_segment_survives() -> None:
    """一个字的段在短剧里是常态（「行」「好」），不能被当成噪声丢掉。"""
    segs = [_seg(0.0, 1.0, "行")]
    out, stats = align_replace(segs, "行。", suspect_only=False)
    assert out[0].text.startswith("行")
    assert stats.replaced == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("U0702，0这是。5五百块算定金。", True),
        ("这是。5块定金", True),
        ("我叫石头。", False),
        ("五百块算定金。", False),
        ("我今年30岁。", False),
        ("第3集开头。", False),
    ],
)
def test_is_suspect_detects_broken_asr_text(text: str, expected: bool) -> None:
    assert is_suspect(text) is expected


def test_clean_segments_are_left_untouched_by_default() -> None:
    """干净段默认不动：第二通道会丢儿化音、抹逗号，净收益为负。"""
    segs = [_seg(0.0, 1.0, "你弟知不知道你一个人在这儿？")]
    out, stats = align_replace(segs, "你弟知不知道你一个人在这。")
    assert out[0].text == "你弟知不知道你一个人在这儿？"
    assert stats.replaced == 0


def test_suspect_segment_gets_cleaned() -> None:
    segs = [
        _seg(0.0, 1.0, "我叫石头。"),
        _seg(1.0, 2.0, "U0702，0这是。5五百块算定金。"),
        _seg(2.0, 3.0, "明天就走。"),
    ]
    out, stats = align_replace(segs, "我叫石头。这是五百块算定金。明天就走。")
    assert out[1].text == "这是五百块算定金。"
    assert out[0].text == "我叫石头。"
    assert out[2].text == "明天就走。"
    assert stats.replaced == 1


def test_colon_prefix_is_protected() -> None:
    """「大哥：」是下游判说话人的信号，不能当错字抹掉。"""
    segs = [_seg(0.0, 1.0, "大哥：洗头不？")]
    out, stats = align_replace(segs, "大哥洗头不。", suspect_only=False)
    assert out[0].text == "大哥：洗头不？"
    assert stats.replaced == 0
