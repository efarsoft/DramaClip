"""worker 就绪行必须带 requested/device/fallback/reason；父进程不得丢弃。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.tts.engines import indextts2


class _FakeStdin:
    def __init__(self, proc: _FakeProc) -> None:
        self._proc = proc

    def write(self, text: str) -> None:
        request = json.loads(text)
        self._proc.stdout.append({"id": request["id"], "ok": True})

    def flush(self) -> None: ...


class _FakeStdout:
    def __init__(self, lines: list[dict[str, Any]]) -> None:
        self._lines = [json.dumps(line) + "\n" for line in lines]

    def append(self, line: dict[str, Any]) -> None:
        self._lines.append(json.dumps(line) + "\n")

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _FakeProc:
    pid = 1

    def __init__(self, lines: list[dict[str, Any]]) -> None:
        self.stdout = _FakeStdout(lines)
        self.stdin = _FakeStdin(self)


def _proc_with(lines: list[dict[str, Any]]) -> subprocess.Popen[str]:
    return _FakeProc(lines)  # type: ignore[return-value]


def test_hello_device_is_kept_for_later_instances(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    proc = _proc_with([
        {"ready": True, "requested": "auto", "device": "cuda",
         "fallback": False, "reason": ""},
    ])
    monkeypatch.setattr(indextts2._BRIDGE, "_proc", proc)
    monkeypatch.setattr(indextts2._BRIDGE, "_hello", {})
    monkeypatch.setattr(indextts2, "_ensure_worker", lambda _d, _device="auto": proc)
    monkeypatch.setattr(indextts2, "runtime_ready", lambda: True)

    path = tmp_path / "out.wav"
    indextts2.IndexTts2Engine(tmp_path, device="auto")._synth_one("你好", "ref.wav", path)
    other = indextts2.IndexTts2Engine(tmp_path, device="auto")
    other._synth_one("你好", "ref.wav", path)

    report = other.compute()
    assert report is not None
    assert (report.resolved, report.actual) == ("cuda", "cuda")
    assert indextts2._BRIDGE._hello[proc]["device"] == "cuda", "第二个实例复用了同一进程的就绪行"


def test_hello_failure_raises_with_worker_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    proc = _proc_with([
        {"ready": False, "error": "请求 CUDA 但探针失败：cuda 不可用"},
    ])
    monkeypatch.setattr(indextts2._BRIDGE, "_proc", proc)
    monkeypatch.setattr(indextts2._BRIDGE, "_hello", {})
    monkeypatch.setattr(indextts2, "_ensure_worker", lambda _d, _device="auto": proc)

    with pytest.raises(RuntimeError, match="请求 CUDA"):
        indextts2.IndexTts2Engine(tmp_path, device="cuda")._synth_one(
            "词", "ref.wav", tmp_path / "o.wav"
        )
