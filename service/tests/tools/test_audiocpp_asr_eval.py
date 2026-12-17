"""audio.cpp ASR 候选评测工具：文本归一化、MOSS 分段口径与汇总。"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import Any

import pytest

from tools import audiocpp_asr_eval as eval_tool


def _wav(path: Path, rate: int = 16000) -> Path:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\0\0" * rate)
    path.write_bytes(buf.getvalue())
    return path


class _FakeHost:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.releases = 0

    def request_task(
        self, model: str, request: dict[str, Any], **_kwargs: Any
    ) -> dict[str, Any]:
        self.calls.append((model, request))
        if model == "moss_transcribe_diarize":
            return {
                "segments": [
                    {"start": 0, "end": 1, "text": "你好，世界。", "speaker_id": "S01"}
                ]
            }
        return {"text": "你好世界"}

    def release(self) -> None:
        self.releases += 1


def test_normalize_text_keeps_han_and_digits_only() -> None:
    assert eval_tool.normalize_text("你好，世界！ ABC 123。") == "你好世界123"


def test_evaluate_uses_parsed_moss_segments_and_weighted_cer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = _wav(tmp_path / "a.wav")
    host = _FakeHost()
    seen: list[tuple[str, str, str]] = []

    def _acquire(
        _data_dir: Path, backend: str, *, requested: str = "auto", reason: str = ""
    ) -> _FakeHost:
        seen.append((backend, requested, reason))
        return host

    monkeypatch.setattr(
        eval_tool.audiocpp_runtime, "backend_for", lambda *_a: ("vulkan", "已装 vulkan 档")
    )
    monkeypatch.setattr(eval_tool.audiocpp_runtime, "acquire_host", _acquire)
    samples = [
        {"id": "a", "audio": str(wav), "reference": "你好世界"},
        {"id": "b", "audio": str(wav), "reference": "别的句子"},
    ]
    result = eval_tool.evaluate(
        samples, ["qwen3_asr", "moss_transcribe_diarize"], tmp_path, device="gpu"
    )
    qwen = result["models"]["qwen3_asr"]
    moss = result["models"]["moss_transcribe_diarize"]
    assert qwen["mean_cer"] == 0.5
    assert moss["samples"][0]["segments"] == 1
    assert moss["samples"][0]["cer"] == 0.0
    assert moss["samples"][1]["cer"] == 1.0
    assert moss["mean_cer"] == 0.5
    assert moss["weighted_cer"] == 0.5
    assert host.releases == 2
    assert host.calls[0][1]["audio"] == str(wav.resolve())
    assert seen == [("vulkan", "gpu", "已装 vulkan 档"), ("vulkan", "gpu", "已装 vulkan 档")]
    assert result["device"] == "gpu"
    assert result["backend"] == "vulkan"


def test_parse_models_falls_back_to_defaults() -> None:
    assert eval_tool._parse_models(" , ") == list(eval_tool.DEFAULT_MODELS)
    assert eval_tool._parse_models("qwen3_asr, moss_transcribe_diarize") == [
        "qwen3_asr",
        "moss_transcribe_diarize",
    ]
