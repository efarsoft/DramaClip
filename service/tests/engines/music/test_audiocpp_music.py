"""audio.cpp 配乐适配：请求映射、WAV 解析与算力回执。"""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.music import audiocpp_music
from dramaclip.engines.music.generator import INSTRUMENTAL_LYRICS, GenerateRequest
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra.model_manager import audio_assets


def _wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\0\0" * 480)
    return buf.getvalue()


def _install_runtime(data_dir: Path) -> None:
    root = audio_assets.tool_dir(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    audio_assets.server_exe(data_dir).write_bytes(b"MZ")
    audio_assets.cli_exe(data_dir).write_bytes(b"MZ")
    (root / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": audio_assets.AUDIOCPP_TAG, "variant": "cpu", "files": []}),
        encoding="utf-8",
    )


class _FakeHost:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0
        self.result: dict[str, Any] = {"audio": base64.b64encode(_wav_bytes()).decode()}

    def request_task(
        self, model_id: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append((model_id, request))
        return self.result

    def release(self) -> None:
        self.releases += 1


def test_synthesize_maps_request_and_writes_wav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    model = audiocpp_music.model_path(models_dir)
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"GGUF")
    monkeypatch.setattr(audiocpp_music, "MODEL_SIZE", 4)
    host = _FakeHost()
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)

    engine = audiocpp_music.AudiocppMusicEngine(models_dir, data_dir=data_dir)
    assert engine.is_available()[0] is True
    request = GenerateRequest(
        caption="warm strings",
        lyrics=INSTRUMENTAL_LYRICS,
        duration_s=120.0,
        bpm=92.4,
        emotion="default",
        seed=7,
    )
    out = engine.synthesize(request, tmp_path / "out")

    assert out.is_file() and out.read_bytes()[:4] == b"RIFF"
    assert host.releases == 1
    assert host.calls == [
        (
            "ace_step",
            {
                "text": "warm strings",
                "lyrics": "",
                "duration_sec": 120.0,
                "bpm": 92,
                "seed": 7,
            },
        )
    ]
    report = engine.compute()
    assert report is not None
    assert report.component == "music.acestep"
    assert report.actual == "cpu"
    assert report.device == "cpu"


def test_synthesize_accepts_named_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    models_dir = data_dir / "models"
    _install_runtime(data_dir)
    model = audiocpp_music.model_path(models_dir)
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"GGUF")
    monkeypatch.setattr(audiocpp_music, "MODEL_SIZE", 4)
    host = _FakeHost()
    host.result = {
        "named_audio_outputs": [
            {"id": "mix", "audio": base64.b64encode(_wav_bytes()).decode()}
        ]
    }
    monkeypatch.setattr(audiocpp_runtime, "acquire_host", lambda *_a, **_k: host)

    engine = audiocpp_music.AudiocppMusicEngine(models_dir, data_dir=data_dir)
    request = GenerateRequest(
        caption="piano", lyrics="", duration_s=60.0, bpm=None, emotion="sadness"
    )
    out = engine.synthesize(request, tmp_path / "out")
    assert out.is_file()
    assert "bpm" not in host.calls[0][1]


def test_missing_model_reports_actionable_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _install_runtime(data_dir)
    engine = audiocpp_music.AudiocppMusicEngine(data_dir / "models", data_dir=data_dir)
    available, reason = engine.is_available()
    assert available is False
    assert "ACE-Step" in reason
