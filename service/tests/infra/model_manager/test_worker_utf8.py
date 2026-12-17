"""worker 协议是 UTF-8：子进程必须按 UTF-8 解码 stdin，否则中文变鬼字。

Windows 中文系统上子进程 stdin 默认走 GBK/surrogateescape，父进程写入的
UTF-8 字节会被解成带孤立代理项的字符串，旧 ASR worker 会安静地识别成鬼话。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import tts_runtime, worker_bridge

_STUB_WORKER = """\
import json, sys
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    req = json.loads(line)
    print(json.dumps({
        "id": req["id"], "ok": True,
        "match": req["text"] == "你好，世界",
    }, ensure_ascii=False), flush=True)
"""


def test_venv_worker_decodes_chinese_as_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = tmp_path / "stub_worker.py"
    stub.write_text(_STUB_WORKER, encoding="utf-8")
    monkeypatch.setattr(tts_runtime, "venv_python", lambda _d: Path(sys.executable))

    worker = worker_bridge.VenvWorker(stub, {})
    try:
        worker.start()
        reply = worker.request({"text": "你好，世界"})
        assert reply["match"] is True, "worker 读到的文本被非 UTF-8 解码污染"
    finally:
        worker.close()


def test_venv_worker_surfaces_stderr_when_startup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = tmp_path / "broken_worker.py"
    stub.write_text(
        "import sys\n"
        "print(\"ModuleNotFoundError: No module named 'funasr'\", file=sys.stderr)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tts_runtime, "venv_python", lambda _d: Path(sys.executable))

    worker = worker_bridge.VenvWorker(stub, {})
    with pytest.raises(RuntimeError, match="No module named 'funasr'"):
        worker.start()
