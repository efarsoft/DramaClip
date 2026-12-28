"""停顿区间装配：ASR 句间间隙优先于能量 speech_zones。"""

from __future__ import annotations

from types import SimpleNamespace

from dramaclip.engines.analysis.dialogue_windows import timed_spans_from_json
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.plan_inputs import silences_of


def _zones(*spans: tuple[float, float]) -> SimpleNamespace:
    return SimpleNamespace(
        speech_zones=[SimpleNamespace(start=start, end=end) for start, end in spans]
    )


def test_asr_gaps_override_sparse_energy_zones() -> None:
    """满混音时能量法只留下一个高能峰；ASR 句段覆盖完整对白，不能再用能量大空隙。"""
    audio = _zones((9.44, 10.08))
    asr = [
        AsrSegment(start=9.40, end=10.80, text="你带回乡下慢慢吃"),
        AsrSegment(start=11.20, end=12.10, text="听到没有"),
    ]

    assert silences_of(audio, asr) == ((0.0, 9.40), (10.80, 11.20))


def test_ocr_spans_fill_asr_missed_dialogue_gaps() -> None:
    audio = _zones((9.44, 10.08))
    asr = [
        AsrSegment(start=9.40, end=10.00, text="上一句"),
        AsrSegment(start=11.00, end=12.10, text="下一句"),
    ]
    ocr = [{"start": 9.95, "end": 11.05, "text": "中间漏转的硬字幕句"}]

    # OCR 覆盖 ASR 中间空隙后，不应把漏转对白误判成可吸附停顿。
    assert silences_of(audio, asr, ocr) == ((0.0, 9.40),)


def test_timed_spans_from_json_is_tolerant() -> None:
    assert timed_spans_from_json('[{"start": 1, "end": 2}]') == [(1.0, 2.0)]
    assert timed_spans_from_json("not-json") == []
    assert timed_spans_from_json('[{"start": 2, "end": 1}]') == []


def test_energy_zones_are_fallback_without_valid_asr_or_ocr() -> None:
    audio = _zones((1.0, 2.0), (3.0, 4.0))

    assert silences_of(audio, None) == ((0.0, 1.0), (2.0, 3.0))
    assert silences_of(audio, []) == ((0.0, 1.0), (2.0, 3.0))
    assert silences_of(audio, [AsrSegment(start=2.0, end=2.0, text="无效句段")]) == (
        (0.0, 1.0),
        (2.0, 3.0),
    )


def test_asr_spans_are_sorted_merged_and_exclude_trailing_gap() -> None:
    asr = [
        AsrSegment(start=3.0, end=4.0, text="第二句"),
        AsrSegment(start=0.8, end=1.4, text="第一句"),
        # 与上一句重叠/相接时不应制造负长度或零长度停顿。
        AsrSegment(start=1.35, end=2.2, text="第一句延续"),
    ]

    assert silences_of(_zones((9.0, 9.5)), asr) == ((0.0, 0.8), (2.2, 3.0))


def test_mapping_spans_are_supported_for_direct_json_callers() -> None:
    assert silences_of(None, [{"start": 1.0, "end": 2.0}]) == ((0.0, 1.0),)


def test_empty_inputs_return_no_silences() -> None:
    assert silences_of(None, None) == ()
    assert silences_of(SimpleNamespace(speech_zones=[]), []) == ()
