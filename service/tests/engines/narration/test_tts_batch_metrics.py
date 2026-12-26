"""配音批次指标（#233）：成功合成后落一条 tts_batch，且不夹带台词/路径。

接线测试走真实 ``synthesize_narration_texts`` 入口 + 假 TTS 引擎，证明事件确实在
成功返回前写入数据目录；字段整形与脱敏由纯函数测试固定。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines.narration import pipeline, synthesis, tts_telemetry
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment

_SOURCE = {"ep1": 300.0}


class _ImmediateTts:
    name = "audiocpp"

    def use_worker_slot(self, _slot: int) -> None:
        pass

    def release_worker(self) -> None:
        pass

    def capabilities(self):  # type: ignore[no-untyped-def]
        return type("Caps", (), {"supports_cloning": False})()

    def synthesize(self, _text: str, _voice, out_path: Path) -> Path:  # type: ignore[no-untyped-def]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"RIFF")
        return out_path


def _plan(texts: list[str]) -> PlanData:
    items = [NarrationText(id=f"n{i}", text=text) for i, text in enumerate(texts)]
    timeline = [
        TimelineSegment(
            episode_id="ep1",
            start=i * 10.0,
            end=i * 10.0 + 8.0,
            audio="narration",
            narration_id=f"n{i}",
        )
        for i in range(len(texts))
    ]
    return PlanData(mode="full_narration", timeline=timeline, narration_texts=items)


def _read_events(data_dir: Path) -> list[dict]:
    path = data_dir / "logs" / "metrics.jsonl"
    assert path.is_file(), "成功配音后应落 metrics.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_synthesize_writes_tts_batch_metric(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: _ImmediateTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: 1.0)
    data_dir = tmp_path / "data"

    pipeline.synthesize_narration_texts(
        _plan(["一", "二", "三"]),
        {"tts.engine": "audiocpp", "hardware.tts_parallel": "1"},
        tmp_path / "work" / "tts",
        source_durations=_SOURCE,
        data_dir=data_dir,
    )

    batches = [row for row in _read_events(data_dir) if row["event"] == "tts_batch"]
    assert len(batches) == 1
    row = batches[0]
    assert row["segments"] == 3
    assert row["dropped"] == 0
    assert row["fit_rounds"] == 0
    assert row["wall_s"] >= 0.0
    assert isinstance(row["engines"], list)
    # 脱敏红线：台词、音色、作业路径都不得进指标。
    assert "text" not in row and "voice" not in row and "path" not in row
    assert "一" not in json.dumps(row, ensure_ascii=False)


def test_record_maps_fit_counts_and_engine_enums(tmp_path: Path) -> None:
    report = SimpleNamespace(
        component="tts",
        requested="auto",
        resolved="cpu",
        actual="cpu",
        fallback=False,
        reason="must-not-leak: 某个底层异常细节",
    )
    tts_telemetry.record_tts_batch(
        tmp_path,
        segments=2,
        wall_s=12.3456,
        fit_stats={
            "rounds": 1,
            "rewritten": 2,
            "accepted": 1,
            "rejected_same": 0,
            "rejected_long": 1,
            "resynth_fail": 0,
        },
        dropped=1,
        reports={"slot-0": report},
    )

    row = [r for r in _read_events(tmp_path) if r["event"] == "tts_batch"][0]
    assert row["wall_s"] == 12.346
    assert row["fit_rounds"] == 1
    assert row["fit_rewritten"] == 2
    assert row["fit_accepted"] == 1
    assert row["fit_rejected_long"] == 1
    assert row["dropped"] == 1
    assert row["engines"] == [
        {
            "component": "tts",
            "requested": "auto",
            "resolved": "cpu",
            "actual": "cpu",
            "fallback": False,
        }
    ]
    assert "must-not-leak" not in (tmp_path / "logs" / "metrics.jsonl").read_text(
        encoding="utf-8"
    )


def test_none_data_dir_is_silent() -> None:
    # 未装配数据目录（纯函数/部分单测）时直接跳过，不抛也不猜路径。
    tts_telemetry.record_tts_batch(
        None, segments=1, wall_s=0.1, fit_stats={}, dropped=0, reports={}
    )
