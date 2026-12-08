"""Fun-ASR-Nano 引擎封装的回归用例（进程层全 mock，不依赖真实权重）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis.asr.nano_gguf import NanoGgufEngine, parse_srt

_SRT = """llama_model_loader: loaded meta data
[sensevoice] some noise

1
00:00:00,780 --> 00:00:30,780
大哥，洗头不进来耍吗？

2
00:00:30,860 --> 00:00:35,220
我叫石头。
"""


def test_parse_srt_ignores_runtime_logs() -> None:
    segs = parse_srt(_SRT)
    assert len(segs) == 2
    assert segs[0].start == pytest.approx(0.78)
    assert segs[0].end == pytest.approx(30.78)
    assert segs[0].text == "大哥，洗头不进来耍吗？"
    assert segs[1].text == "我叫石头。"


def test_parse_srt_empty_returns_nothing() -> None:
    assert parse_srt("no srt here") == []


def _engine(tmp_path: Path) -> NanoGgufEngine:
    runtime = tmp_path / "rt"
    models = tmp_path / "models"
    runtime.mkdir()
    models.mkdir()
    (runtime / "llama-funasr-cli.exe").write_bytes(b"exe")
    for name in ("funasr-encoder-f16.gguf", "qwen3-0.6b-q4km.gguf", "fsmn-vad.gguf"):
        (models / name).write_bytes(b"w")
    return NanoGgufEngine(runtime, models)


def test_transcribe_returns_segments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"\0" * 64000)

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, _SRT, "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    segs = _engine(tmp_path).transcribe(wav)
    assert [s.text for s in segs] == ["大哥，洗头不进来耍吗？", "我叫石头。"]


def test_nonzero_exit_raises_with_detail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"\0" * 64000)

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 2, "", "model file not found")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="model file not found"):
        _engine(tmp_path).transcribe(wav)


def test_missing_weight_raises_before_spawn(tmp_path: Path) -> None:
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"\0" * 64000)
    engine = _engine(tmp_path)
    (tmp_path / "models" / "fsmn-vad.gguf").unlink()
    with pytest.raises(RuntimeError, match="权重缺失"):
        engine.transcribe(wav)
