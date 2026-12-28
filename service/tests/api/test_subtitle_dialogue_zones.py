from __future__ import annotations

import json
from types import SimpleNamespace

from dramaclip.api import subtitle_prepare
from dramaclip.engines.exporter import bed_level
from dramaclip.engines.narration.models import PlanData, TimelineSegment


def _preparer_with_record(monkeypatch, record: dict[str, object]):
    monkeypatch.setattr(
        subtitle_prepare.analysis_repo, "get", lambda _conn, _episode_id: record
    )
    plan = PlanData(
        mode="full_narration",
        timeline=[TimelineSegment(episode_id="ep1", start=8.0, end=14.0, audio="ducked")],
    )
    context = SimpleNamespace(conn=object(), settings={})
    return subtitle_prepare.SubtitlePreparer(context, plan, "export-1", (1080, 1920))


def test_ocr_dwell_zones_fill_missing_asr_for_bed_level(monkeypatch) -> None:
    """ASR 漏转时，OCR 字幕驻留窗仍应告诉压底逻辑这段有对白。"""
    record = {
        "asr_segments": "[]",
        "ocr_segments": json.dumps(
            [{"start": 10.0, "end": 12.2, "text": "漏转的硬字幕"}]
        ),
        "subtitle_band": None,
    }

    preparer = _preparer_with_record(monkeypatch, record)

    zones = preparer.dialogue_zones["ep1"]
    assert [(zone.start, zone.end) for zone in zones] == [(10.0, 12.2)]
    # OCR 只贡献时间窗，不冒充 ASR 原文/词戳。
    assert preparer.dialogue_items == {}
    assert (
        bed_level.bed_volume(
            "ducked", zones=zones, start=8.0, end=14.0, lift=True
        )
        == bed_level._DIALOGUE_BED_VOLUME
    )


def test_asr_and_ocr_zones_are_merged_but_items_remain_asr_only(monkeypatch) -> None:
    record = {
        "asr_segments": json.dumps(
            [{"start": 9.0, "end": 10.0, "text": "上句"}]
        ),
        "ocr_segments": json.dumps(
            [{"start": 9.9, "end": 12.0, "text": "上句和漏转句"}]
        ),
        "subtitle_band": None,
    }

    preparer = _preparer_with_record(monkeypatch, record)

    zones = preparer.dialogue_zones["ep1"]
    assert [(zone.start, zone.end) for zone in zones] == [(9.0, 12.0)]
    assert list(preparer.dialogue_items["ep1"]) == [
        {"start": 9.0, "end": 10.0, "text": "上句"}
    ]
