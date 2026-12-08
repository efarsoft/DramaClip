"""桥协议纪律：共享 worker 的串行化（IO 锁）、就绪行只消费一次、关停钩子。

不需要隔离 venv——_ensure_worker/runtime_ready 全部替身，只钉协议与并发行为。
锁的「不插队」本身无法从外部观测（应答只带 ok 与否），这里钉住的是并发下
协议不炸、就绪行恰好读一次、失败应答原文上抛、关停幂等。
"""

from __future__ import annotations

import io
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.engines.tts import local_bridge
from dramaclip.engines.tts.engines import indextts2 as mod
from dramaclip.engines.tts.engines.indextts2 import IndexTts2Engine


class _FakeStdin(io.TextIOBase):
    def __init__(self, proc: _FakeProc) -> None:
        self._proc = proc

    def write(self, job_line: str) -> int:
        self._proc.handle(json.loads(job_line))
        return len(job_line)

    def flush(self) -> None: ...


class _FakeProc:
    """同步应答的假 worker：write 即处理并排应答；terminate 记账。"""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.replies: list[str] = ['{"ready": true, "device": "cpu"}']
        self.terminated = False
        self.stdin = _FakeStdin(self)
        self.stdout = self

    def handle(self, job: dict[str, Any]) -> None:
        self.jobs.append(job)
        self.replies.append(json.dumps({"id": job["id"], "ok": True}))

    def readline(self) -> str:
        return self.replies.pop(0) + "\n"

    def poll(self) -> int | None:
        return 1 if self.terminated else None

    def terminate(self) -> None:
        self.terminated = True


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> _FakeProc:
    proc = _FakeProc()
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_worker", lambda _d, _device="auto": proc)
    return proc


def test_ready_line_consumed_once_across_engine_instances(
    tmp_path: Path, bridge: _FakeProc
) -> None:
    IndexTts2Engine(tmp_path)._synth_one("a", "r.wav", tmp_path / "a.wav")
    IndexTts2Engine(tmp_path)._synth_one("b", "r.wav", tmp_path / "b.wav")

    assert len(bridge.jobs) == 2
    assert bridge.replies == [], "就绪行只被首个实例消费一次，第二个实例不再读"


def test_concurrent_synth_all_complete_and_ready_read_once(
    tmp_path: Path, bridge: _FakeProc
) -> None:
    engines = [IndexTts2Engine(tmp_path) for _ in range(4)]
    errors: list[BaseException] = []

    def run(index: int) -> None:
        try:
            engines[index]._synth_one(f"t{index}", "r.wav", tmp_path / f"o{index}.wav")
        except BaseException as exc:  # noqa: BLE001 - 线程内异常收集后统一断言
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert len(bridge.jobs) == 4
    assert bridge.replies == []


def test_failure_reply_raises_with_worker_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = _FakeProc()
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_worker", lambda _d, _device="auto": proc)

    def fail_with_request_id(job: dict[str, Any]) -> None:
        proc.replies.append(json.dumps({"id": job["id"], "ok": False, "error": "boom"}))

    monkeypatch.setattr(proc, "handle", fail_with_request_id)

    with pytest.raises(RuntimeError, match="boom"):
        IndexTts2Engine(tmp_path)._synth_one("x", "r.wav", tmp_path / "x.wav")


def test_shutdown_worker_terminates_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proc = _FakeProc()
    monkeypatch.setattr(mod._BRIDGE, "_proc", proc)

    mod.shutdown_worker()

    assert proc.terminated
    assert mod._BRIDGE._proc is None
    mod.shutdown_worker()  # 再收一次：无进程在场也不炸


def test_worker_respawn_resets_hello_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _FakeProc()
    dead.terminated = True  # poll() -> 1：旧进程已死，强制走重拉分支
    monkeypatch.setattr(mod._BRIDGE, "_proc", dead)
    monkeypatch.setattr(mod._BRIDGE, "_proc_device", "auto")
    monkeypatch.setattr(mod._BRIDGE, "_hello", {dead: {"ready": True, "device": "cpu"}})
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    fresh = _FakeProc()

    def fake_popen(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return fresh

    fake_subprocess = SimpleNamespace(
        Popen=fake_popen,
        PIPE=subprocess.PIPE,
        CREATE_NO_WINDOW=0,
    )
    # Popen 在 local_bridge 单源里发起：桩打桥模块，不是引擎模块
    monkeypatch.setattr(local_bridge, "subprocess", fake_subprocess)

    IndexTts2Engine(tmp_path)._synth_one("x", "r.wav", tmp_path / "x.wav")

    assert fresh.replies == [], "新进程的就绪行被重新读过（不是沿用旧进程状态）"
    assert len(fresh.jobs) == 1
    assert dead not in mod._BRIDGE._hello, "旧进程的就绪行随进程一起作废"


class _HungProc:
    """readline 永远阻塞（worker 卡死形态），直到看门狗 kill 才返回 EOF。"""

    def __init__(self) -> None:
        self.killed = threading.Event()
        self.stdin = io.StringIO()
        self.stdout = self

    def readline(self) -> str:
        self.killed.wait(timeout=10)
        return ""

    def kill(self) -> None:
        self.killed.set()

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        self.killed.set()


def test_watchdog_kills_hung_worker_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """看门狗是两引擎共有的生死线：worker 挂死时超时杀进程、报错、IO 锁可释放。"""
    proc = _HungProc()
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_worker", lambda _d, _device="auto": proc)
    monkeypatch.setattr(mod._BRIDGE, "_synth_timeout_s", 0.2)
    # 就绪行已消费过：直接进入合成应答的阻塞 readline
    monkeypatch.setattr(mod._BRIDGE, "_hello", {proc: {"ready": True, "device": "cpu"}})

    with pytest.raises(RuntimeError, match="看门狗"):
        IndexTts2Engine(tmp_path)._synth_one("x", "r.wav", tmp_path / "x.wav")
    assert proc.killed.is_set(), "挂死的 worker 被看门狗杀掉，IO 锁才可能释放"


class _OkProbe:
    returncode = 0
    stderr = b""


def test_probe_success_is_cached_and_uses_the_wide_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """探针成功后进程内永久缓存：逐段合成每段再跑一次 import 是纯开销。"""
    calls: list[float] = []

    def fake_run(*_args: Any, **kwargs: Any) -> _OkProbe:
        calls.append(kwargs.get("timeout"))
        return _OkProbe()

    monkeypatch.setattr(mod, "_venv_missing", lambda: None)
    monkeypatch.setattr(mod, "_RUNTIME_OK", None)
    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    assert mod.runtime_ready() is True
    assert mod.runtime_ready() is True
    assert len(calls) == 1, "成功后应命中缓存"
    assert calls[0] == mod._PROBE_TIMEOUT_S
    assert calls[0] > 30, "17:54 六并发全超时就是 30s 预算太紧，不许退回 30s"


def test_probe_timeout_keeps_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时要留人话原因：原来失败只回一个 False，日志里看不出是超时还是没装。"""

    def boom(*_args: Any, **_kwargs: Any) -> _OkProbe:
        raise mod.subprocess.TimeoutExpired(cmd="probe", timeout=1.0)

    monkeypatch.setattr(mod, "_venv_missing", lambda: None)
    monkeypatch.setattr(mod, "_RUNTIME_OK", None)
    monkeypatch.setattr(mod, "_RUNTIME_PROBE_ERROR", "")
    monkeypatch.setattr(mod.subprocess, "run", boom)

    assert mod.runtime_ready() is False
    assert "超时" in mod._RUNTIME_PROBE_ERROR


def test_missing_venv_is_still_a_hard_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真没装（python.exe 不存在）必须立刻拦住，并说清缺什么。"""
    monkeypatch.setattr(mod, "_venv_missing", lambda: "找不到隔离 Python：Z:/nope/python.exe")

    with pytest.raises(RuntimeError, match="本地运行环境不可用"):
        IndexTts2Engine(tmp_path).synthesize("x", "", tmp_path / "x.wav")


def test_probe_failure_does_not_block_the_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """探针没通过不等于环境坏了：流程继续走到参考音频校验，由 worker 的真实
    失败兜底。2026-12-08 17:54 六条出片全被判「未就绪」，就是探针越权当门禁。"""
    monkeypatch.setattr(mod, "_venv_missing", lambda: None)
    monkeypatch.setattr(mod, "runtime_ready", lambda: False)

    with pytest.raises(ValueError, match="参考音频"):
        IndexTts2Engine(tmp_path).synthesize("x", "", tmp_path / "x.wav")
