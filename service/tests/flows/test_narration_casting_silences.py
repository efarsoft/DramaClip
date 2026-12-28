from __future__ import annotations

import json
from types import SimpleNamespace

from dramaclip.flows import narration as narration_flow


def test_casting_prefers_asr_and_ocr_gaps_over_energy_zones(monkeypatch) -> None:
    record = {
        "conflict_scores": "[]",
        "highlights": "[]",
        "visual_track": None,
        "audio_features": json.dumps(
            {"speech_zones": [{"start": 9.44, "end": 10.08}], "silence_ratio": 0.9}
        ),
        "asr_segments": json.dumps(
            [
                {"start": 9.4, "end": 10.0, "text": "上一句"},
                {"start": 11.0, "end": 12.1, "text": "下一句"},
            ]
        ),
        "ocr_segments": json.dumps(
            [{"start": 9.95, "end": 11.05, "text": "中间漏转的硬字幕"}]
        ),
    }
    monkeypatch.setattr(
        narration_flow.analysis_repo, "get", lambda _conn, _episode_id: record
    )

    context = SimpleNamespace(conn=object(), notifier=SimpleNamespace(log=lambda *a, **k: None))
    episodes = [{"id": "ep1", "episode_number": 1}]
    variant = SimpleNamespace(episode_numbers=[1])

    _scenes, _highlights, material = narration_flow._casting_for(
        context, episodes, variant
    )

    assert material["ep1"].silences == ((0.0, 9.4),)
