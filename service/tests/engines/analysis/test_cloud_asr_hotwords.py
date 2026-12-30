"""云端 ASR 热词/语种透传：hotwords → vocabulary，language → language_hints。"""

from __future__ import annotations

import json
import urllib.request
import wave
from pathlib import Path

import pytest

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr import cloud as cloud_module
from dramaclip.engines.analysis.asr.cloud import (
    DashscopeCloudAsrEngine,
    _language_hints_of,
    _vocabulary_of,
)


def _write_wav(path: Path, seconds: float = 0.1, rate: int = 16000) -> None:
    frame_count = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frame_count)


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


def _capture_payload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict:
    captured: dict = {}

    def fake_urlopen(request: urllib.request.Request, timeout: float | None = None):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return _FakeResponse({"output": {"sentence": {"text": "识别结果"}}})

    monkeypatch.setattr(cloud_module.urllib.request, "urlopen", fake_urlopen)
    wav = tmp_path / "clip.wav"
    _write_wav(wav)
    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=False)
    engine._call(
        wav,
        sample_rate=16000,
        clip_seconds=0.1,
        vocabulary={"重案组": 5},
        language_hints=["zh"],
    )
    return captured["payload"]


def test_call_sends_vocabulary_and_language_hints(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = _capture_payload(monkeypatch, tmp_path)
    parameters = payload["parameters"]
    assert parameters["vocabulary"] == {"重案组": 5}
    assert parameters["language_hints"] == ["zh"]
    assert "speaker_diarization_enabled" not in parameters


def test_call_omits_empty_vocabulary_and_hints(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict = {}

    def fake_urlopen(request: urllib.request.Request, timeout: float | None = None):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        return _FakeResponse({"output": {"sentence": {"text": "识别结果"}}})

    monkeypatch.setattr(cloud_module.urllib.request, "urlopen", fake_urlopen)
    wav = tmp_path / "clip.wav"
    _write_wav(wav)
    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=False)
    engine._call(wav, sample_rate=16000, clip_seconds=0.1, vocabulary={}, language_hints=[])
    parameters = captured["payload"]["parameters"]
    assert "vocabulary" not in parameters
    assert "language_hints" not in parameters


def test_transcribe_forwards_hotwords_and_language(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    clip = pause_split.Clip(0.0, 0.1)
    monkeypatch.setattr(DashscopeCloudAsrEngine, "_chunks", lambda self, wav_path: [clip])
    monkeypatch.setattr(
        pause_split,
        "split_wav",
        lambda wav_path, chunks, work_dir: [(clip, work_dir / "clip-00.wav")],
    )
    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=False)
    seen: dict = {}

    def fake_call(clip_path: Path, **kwargs: object):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(engine, "_call", fake_call)
    engine.transcribe(wav, language="yue", hotwords="重案组 重案组 林小姐")

    assert seen["vocabulary"] == {"重案组": 5, "林小姐": 5}
    assert seen["language_hints"] == ["yue"]


def test_vocabulary_dedupes_and_caps() -> None:
    assert _vocabulary_of("") == {}
    assert _vocabulary_of("  ") == {}
    assert _vocabulary_of("甲 乙 甲") == {"甲": 5, "乙": 5}
    many = " ".join(f"词{i}" for i in range(2100))
    vocab = _vocabulary_of(many)
    assert len(vocab) == 2000


def test_language_hints_skip_auto_and_empty() -> None:
    assert _language_hints_of("") == []
    assert _language_hints_of("  ") == []
    assert _language_hints_of("auto") == []
    assert _language_hints_of("AUTO") == []
    assert _language_hints_of(" zh ") == ["zh"]


def test_engine_declares_hotword_support() -> None:
    engine = DashscopeCloudAsrEngine(api_key="sk-test")
    assert engine.supports_hotwords is True
