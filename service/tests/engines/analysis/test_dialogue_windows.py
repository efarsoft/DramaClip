from __future__ import annotations

from dramaclip.engines.analysis.dialogue_windows import (
    gap_spans,
    merge_span_groups,
    timed_spans_from_json,
)
from dramaclip.engines.analysis.models import AsrSegment, OcrSegment


def test_merge_accepts_models_mappings_and_tuples() -> None:
    spans = merge_span_groups(
        [AsrSegment(start=3.0, end=4.0, text="后")],
        [{"start": 0.8, "end": 1.4}],
        [(1.35, 2.2)],
    )

    assert spans == [(0.8, 2.2), (3.0, 4.0)]


def test_gap_spans_include_leading_and_internal_but_not_trailing() -> None:
    assert gap_spans([(1.0, 2.0), (3.0, 4.0)]) == ((0.0, 1.0), (2.0, 3.0))


def test_timed_spans_from_json_degrades_bad_payload() -> None:
    assert timed_spans_from_json('[{"start": 1, "end": 2}]') == [(1.0, 2.0)]
    assert timed_spans_from_json('[{"start": 2, "end": 1}]') == []
    assert timed_spans_from_json("not-json") == []
    assert timed_spans_from_json({"start": 1, "end": 2}) == []
    assert timed_spans_from_json(None) == []


def test_ocr_models_are_accepted() -> None:
    assert merge_span_groups([OcrSegment(start=1.0, end=2.0, text="字幕")]) == [
        (1.0, 2.0)
    ]
