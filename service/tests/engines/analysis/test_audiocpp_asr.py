"""audio.cpp MOSS 转写适配：结果解析、请求映射与错误前置检查。"""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis.asr import audiocpp as audiocpp_asr
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra.model_manager import audio_assets


def _make_wav(path: Path, *, rate: int = 16000) -> Path:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\0\0" * rate)
    path.write_bytes(buf.getvalue())
    return path


def _install_runtime(data_dir: Path) -> None:
    root = audio_assets.tool_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    audio_assets.server_exe(data_dir).write_bytes(b"MZ")
    audio_assets.cli_exe(data_dir).write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "cpu", "files": []}),
        encoding="utf-8",
    )


def _write_model(models_dir: Path) -> None:
    path = audiocpp_asr.model_path(models_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF")


class _FakeHost:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append((model_id, request))
        return self.result

    def release(self) -> None:
        self.releases += 1


_RESULT = {
    "text": "[0.39][S01]你好，这是共享宿主测试。[2.85]",
    "segments": [
        {
            "start_sample": 9360,
            "end_sample": 68400,
            "confidence": 0,
            "text": "你好，这是共享宿主测试。",
        }
    ],
    "speaker_turns": [
        {
            "start_sample": 9360,
            "end_sample": 68400,
            "speaker_id": "S01",
            "confidence": 0,
            "text": "你好，这是共享宿主测试。",
        }
    ],
}


def test_parse_result_converts_samples_with_input_rate() -> None:
    segments = audiocpp_asr.parse_result(_RESULT, sample_rate=24000, diarize=True)
    assert len(segments) == 1
    assert segments[0].start == pytest.approx(0.39)
    assert segments[0].end == pytest.approx(2.85)
    assert segments[0].text == "你好，这是共享宿主测试。"
    assert segments[0].speaker == "S01"


def test_parse_result_can_disable_diarization_and_falls_back_to_turns() -> None:
    plain = audiocpp_asr.parse_result(_RESULT, sample_rate=24000, diarize=False)
    assert plain[0].speaker is None

    turns_only = {"speaker_turns": _RESULT["speaker_turns"]}
    fallback = audiocpp_asr.parse_result(turns_only, sample_rate=24000, diarize=True)
    assert len(fallback) == 1
    assert fallback[0].speaker == "S01"


def test_transcribe_uses_shared_host_and_records_compute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    _write_model(models_dir)
    monkeypatch.setattr(audiocpp_asr, "MODEL_SIZE", 4)
    host = _FakeHost(_RESULT)
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)
    wav = _make_wav(tmp_path / "voice.wav", rate=24000)

    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir, device="cpu")
    segments = engine.transcribe(wav, "zh")

    assert [s.text for s in segments] == ["你好，这是共享宿主测试。"]
    assert host.releases == 1
    assert host.calls[0][0] == "moss_transcribe_diarize"
    assert host.calls[0][1] == {"audio": str(wav.resolve()), "language": "zh"}
    report = engine.compute()
    assert report is not None
    assert report.component == "asr.audiocpp"
    assert report.actual == "cpu"


def test_transcribe_rejects_hotwords_without_touching_runtime(tmp_path: Path) -> None:
    engine = audiocpp_asr.AudiocppAsrEngine(tmp_path / "models", data_dir=tmp_path)
    with pytest.raises(ValueError, match="不支持热词"):
        engine.transcribe(tmp_path / "voice.wav", "zh", hotwords="角色名")


def test_missing_runtime_or_model_has_actionable_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    engine = audiocpp_asr.AudiocppAsrEngine(models_dir, data_dir=data_dir)
    with pytest.raises(RuntimeError, match="audio.cpp 运行时未安装"):
        engine.transcribe(tmp_path / "voice.wav", "zh")

    _install_runtime(data_dir)
    with pytest.raises(RuntimeError, match="MOSS 转写模型"):
        engine.transcribe(tmp_path / "voice.wav", "zh")
