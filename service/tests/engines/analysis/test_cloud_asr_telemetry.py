"""云端 ASR 调用级计数：切片/空片/网络重试聚合与批次作用域。

关键回归：多片并发跑在独立线程池，ContextVar 不会自动传播；若提交前不复制
上下文，worker 内的计数会落到空作用域而全部丢失（cloud_chunks=0）。这些用例
不发真实网络，_call/urlopen 全部替身。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

import pytest

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr import cloud as cloud_module
from dramaclip.engines.analysis.asr import cloud_telemetry
from dramaclip.engines.analysis.asr.cloud import DashscopeCloudAsrEngine


def _write_wav(path: Path, seconds: float = 0.1, rate: int = 16000) -> None:
    frame_count = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frame_count)


def _sentence(text: str) -> dict:
    return {
        "begin_time": 0,
        "end_time": 500,
        "text": text,
        "words": [
            {"text": text, "speaker_id": 0, "begin_time": 0, "end_time": 500}
        ],
    }


def _install_clips(monkeypatch: pytest.MonkeyPatch, starts: list[float]) -> None:
    clips = [pause_split.Clip(start, start + 10.0) for start in starts]
    monkeypatch.setattr(
        DashscopeCloudAsrEngine, "_chunks", lambda self, wav_path: clips
    )

    def fake_split(wav_path: Path, chunks: list, work_dir: Path):
        return [
            (clip, work_dir / f"clip-{index:02d}.wav")
            for index, clip in enumerate(chunks)
        ]

    monkeypatch.setattr(pause_split, "split_wav", fake_split)


def _clip_index(clip_path: Path) -> int:
    digits = "".join(ch for ch in clip_path.stem if ch.isdigit())
    return int(digits)


def test_chunk_metrics_aggregate_across_pool_threads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    _install_clips(monkeypatch, [0.0, 10.0, 20.0])
    engine = DashscopeCloudAsrEngine(api_key="sk-test")

    def fake_call(clip_path: Path, *, sample_rate: int, clip_seconds: float):
        time.sleep(0.02)
        return [_sentence(f"台词{_clip_index(clip_path)}")]

    monkeypatch.setattr(engine, "_call", fake_call)

    with cloud_telemetry.cloud_asr_batch() as counters:
        engine.transcribe(wav)
        snapshot = counters.snapshot()

    assert snapshot["cloud_chunks"] == 3
    assert snapshot["cloud_empty_chunks"] == 0
    assert snapshot["cloud_net_retries"] == 0
    assert snapshot["cloud_chunk_wall_s"] >= 0.06
    assert snapshot["cloud_chunk_max_s"] >= 0.02


def test_empty_chunks_counted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    _install_clips(monkeypatch, [0.0, 10.0])
    engine = DashscopeCloudAsrEngine(api_key="sk-test")

    def fake_call(clip_path: Path, *, sample_rate: int, clip_seconds: float):
        if _clip_index(clip_path) == 1:
            return []  # 静音/纯 BGM 片：无句子但请求确实发生
        return [_sentence("有词")]

    monkeypatch.setattr(engine, "_call", fake_call)

    with cloud_telemetry.cloud_asr_batch() as counters:
        engine.transcribe(wav)
        snapshot = counters.snapshot()

    assert snapshot["cloud_chunks"] == 2
    assert snapshot["cloud_empty_chunks"] == 1


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


def test_network_retries_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = DashscopeCloudAsrEngine(api_key="sk-test")
    attempts = {"n": 0}

    def fake_urlopen(request: object, timeout: float | None = None):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise urllib.error.URLError("connection reset")
        return _FakeResponse({"output": {"sentence": {"text": "恢复"}}})

    monkeypatch.setattr(cloud_module.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(cloud_module.time, "sleep", lambda _seconds: None)

    request = urllib.request.Request("https://example.invalid/asr")
    with cloud_telemetry.cloud_asr_batch() as counters:
        body = engine._send(request)
        snapshot = counters.snapshot()

    assert attempts["n"] == 3
    assert body["output"]["sentence"]["text"] == "恢复"
    assert snapshot["cloud_net_retries"] == 2


def test_batch_scope_starts_clean_and_resets() -> None:
    cloud_telemetry.record_chunk(wall_s=1.0, empty=False)  # 无作用域：空操作

    with cloud_telemetry.cloud_asr_batch() as first:
        cloud_telemetry.record_chunk(wall_s=1.0, empty=False)
        assert first.snapshot()["cloud_chunks"] == 1

    with cloud_telemetry.cloud_asr_batch() as second:
        assert second.snapshot()["cloud_chunks"] == 0
        cloud_telemetry.record_net_retry()
        assert second.snapshot()["cloud_net_retries"] == 1
