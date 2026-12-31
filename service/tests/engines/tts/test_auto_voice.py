"""auto_voice：从剧集自动提取主角参考音色的选段与抽取。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.tts import auto_voice


def _seg(start: float, end: float, speaker: str) -> dict[str, Any]:
    text = "台词" * max(1, int(end - start))
    return {"start": start, "end": end, "text": text, "speaker": speaker}


def test_lead_speaker_is_the_one_with_most_lines() -> None:
    segs = [_seg(0, 2.0, "A"), _seg(2, 4.0, "B"), _seg(4, 9.0, "A")]
    assert auto_voice._lead_speaker(segs) == "A"


def test_lead_speaker_none_without_labels() -> None:
    segs = [{"start": 0, "end": 2, "text": "旧数据无标签"}]
    assert auto_voice._lead_speaker(segs) is None


def test_pick_span_prefers_closest_to_target() -> None:
    segs = [_seg(0, 5.0, "A"), _seg(10, 17.5, "A"), _seg(20, 25.0, "A")]
    span = auto_voice._pick_span(segs, "A")
    assert span == pytest.approx((10.0, 17.5))


def test_pick_span_trims_long_segment() -> None:
    segs = [_seg(0, 20.0, "A")]
    span = auto_voice._pick_span(segs, "A")
    assert span is not None
    start, end = span
    assert end - start == pytest.approx(auto_voice._TARGET_S)


def test_pick_span_none_when_all_too_short() -> None:
    segs = [_seg(0, 2.0, "A"), _seg(3, 5.0, "A")]
    assert auto_voice._pick_span(segs, "A") is None


def test_segments_of_tolerates_garbage() -> None:
    assert auto_voice._segments_of({"asr_segments": "not-json"}) == []
    assert auto_voice._segments_of({}) == []


def _episode(number: int) -> dict[str, Any]:
    return {"id": f"ep{number}", "source_path": f"ep{number}.mp4"}


def _analysis(segments: list[dict[str, Any]]) -> dict[str, Any]:
    return {"asr_segments": json.dumps(segments, ensure_ascii=False)}


def test_rank_speakers_orders_by_volume_and_tie() -> None:
    episodes = [_episode(1), _episode(2)]
    analysis = {
        "ep1": _analysis([_seg(0, 5.0, "B"), _seg(5, 10.0, "A"), _seg(10, 15.0, "C")]),
        "ep2": _analysis([_seg(0, 6.0, "A")]),
    }
    assert auto_voice.rank_speakers(analysis, episodes) == ["A", "B", "C"]


def test_pick_dual_spans_returns_two_distinct_speakers() -> None:
    episodes = [_episode(1), _episode(2)]
    analysis = {
        "ep1": _analysis([_seg(0, 5.0, "A"), _seg(10, 15.0, "B")]),
        "ep2": _analysis([_seg(0, 7.0, "A"), _seg(20, 23.0, "B")]),
    }
    picked = auto_voice.pick_dual_spans(analysis, episodes)
    assert [(row["id"], start, end, speaker) for row, start, end, speaker in picked] == [
        ("ep2", 0.0, 7.0, "A"),
        ("ep1", 10.0, 15.0, "B"),
    ]


def test_pick_dual_spans_skips_speaker_without_usable_span() -> None:
    episodes = [_episode(1)]
    analysis = {
        "ep1": _analysis(
            [
                _seg(0, 2.0, "A"),
                _seg(2, 4.0, "A"),
                _seg(4, 6.0, "A"),
                _seg(6, 8.0, "A"),
                _seg(20, 26.0, "B"),
            ]
        )
    }
    picked = auto_voice.pick_dual_spans(analysis, episodes)
    assert [(row["id"], start, end, speaker) for row, start, end, speaker in picked] == [
        ("ep1", 20.0, 26.0, "B")
    ]


def test_pick_best_span_for_targets_named_speaker() -> None:
    episodes = [_episode(2)]
    analysis = {"ep2": _analysis([_seg(0, 5.0, "A"), _seg(10, 16.0, "B")])}
    span = auto_voice.pick_best_span_for(analysis, episodes, "B")
    assert span is not None
    row, start, end, speaker = span
    assert (row["id"], start, end, speaker) == ("ep2", 10.0, 16.0, "B")


def test_extract_auto_voice_for_missing_speaker_reports_name(tmp_path: Path) -> None:
    episodes = [_episode(1)]
    analysis = {"ep1": _analysis([_seg(0, 6.0, "A")])}
    with pytest.raises(ValueError, match="说话人「B」"):
        auto_voice.extract_auto_voice(analysis, tmp_path, episodes, speaker="B")
