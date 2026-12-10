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

    def kill(self) -> None:
        self.terminated = True


class _CrashOnceProc(_FakeProc):
    """首请求后进程退出：write 成功，但 readline 立刻 EOF。"""

    def __init__(self) -> None:
        super().__init__()
        self.dead = False

    def handle(self, job: dict[str, Any]) -> None:
        self.jobs.append(job)
        self.dead = True

    def readline(self) -> str:
        if self.dead:
            return ""
        return super().readline()

    def poll(self) -> int | None:
        return 1 if self.dead or self.terminated else None


class _BlockingCrashProc(_FakeProc):
    """首个合成应答阻塞，测试放行后模拟进程崩溃 EOF。"""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.dead = False

    def handle(self, job: dict[str, Any]) -> None:
        self.jobs.append(job)

    def readline(self) -> str:
        if self.dead:
            return ""
        if self.jobs and not self.entered.is_set():
            self.entered.set()
            self.release.wait(timeout=5)
            self.dead = True
            return ""
        return super().readline()

    def poll(self) -> int | None:
        return 1 if self.dead or self.terminated else None


class _BrokenStdin(io.TextIOBase):
    def write(self, _line: str) -> int:
        raise BrokenPipeError("worker pipe closed")

    def flush(self) -> None: ...


class _BrokenPipeProc(_FakeProc):
    """进程已死但句柄还在：当前实现会在 stdin.write 抛裸 BrokenPipeError。"""

    def __init__(self) -> None:
        super().__init__()
        self.stdin = _BrokenStdin()

    def poll(self) -> int | None:
        return None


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


def test_crashed_worker_is_rebuilt_and_request_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    crashed = _CrashOnceProc()
    fresh = _FakeProc()
    procs = iter([crashed, fresh])
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_slot_worker", lambda *args, **kwargs: next(procs))
    monkeypatch.setattr(mod._BRIDGE, "_proc", crashed)
    monkeypatch.setattr(mod._BRIDGE, "_hello", {crashed: {"ready": True, "device": "cpu"}})

    IndexTts2Engine(tmp_path)._synth_one("x", "r.wav", tmp_path / "x.wav")

    assert len(crashed.jobs) == 1
    assert len(fresh.jobs) == 1, "进程崩溃后当前请求应重建 worker 重试，而不是只留给下一段"


def test_broken_pipe_is_rebuilt_and_request_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = _BrokenPipeProc()
    fresh = _FakeProc()
    procs = iter([broken, fresh])
    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_slot_worker", lambda *args, **kwargs: next(procs))
    monkeypatch.setattr(mod._BRIDGE, "_proc", broken)
    monkeypatch.setattr(mod._BRIDGE, "_hello", {broken: {"ready": True, "device": "cpu"}})

    IndexTts2Engine(tmp_path)._synth_one("x", "r.wav", tmp_path / "x.wav")

    assert len(fresh.jobs) == 1, "broken pipe 应转为 worker 传输故障并重建重试"


def test_concurrent_waiters_rebuild_after_peer_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    crashed = _BlockingCrashProc()
    fresh = _FakeProc()
    lock = threading.Lock()
    calls = 0
    second_ensure = threading.Event()

    def ensure(*args: Any, **kwargs: Any) -> _FakeProc:
        nonlocal calls
        with lock:
            calls += 1
            current = calls
        if current == 2:
            second_ensure.set()
        return crashed if current <= 2 else fresh

    monkeypatch.setattr(mod, "runtime_ready", lambda: True)
    monkeypatch.setattr(mod, "_ensure_slot_worker", ensure)
    monkeypatch.setattr(mod._BRIDGE, "_proc", crashed)
    monkeypatch.setattr(mod._BRIDGE, "_hello", {crashed: {"ready": True, "device": "cpu"}})
    errors: list[BaseException] = []

    def run(index: int) -> None:
        try:
            IndexTts2Engine(tmp_path)._synth_one(f"t{index}", "r.wav", tmp_path / f"o{index}.wav")
        except BaseException as exc:  # noqa: BLE001 - 线程内异常统一断言
            errors.append(exc)

    first = threading.Thread(target=run, args=(0,))
    second = threading.Thread(target=run, args=(1,))
    first.start()
    assert crashed.entered.wait(timeout=2), "首个请求未进入合成应答"
    second.start()
    assert second_ensure.wait(timeout=2), "第二个导出未拿到旧 worker 句柄"
    crashed.release.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert errors == []
    assert len(fresh.jobs) == 2, "旧 worker 崩溃后两个当前请求都应重建重试，不该级联失败"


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


class _FakeAuxProc:
    """辅助模型补齐子进程替身：给几行输出 + 退出码，wait 立即返回。"""

    def __init__(self, lines: list[str], code: int) -> None:
        self.stdout = iter([f"{line}\n" for line in lines])
        self._code = code
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        return self._code

    def kill(self) -> None:
        self.killed = True


def _fake_venv(tmp_path: Path) -> Path:
    py = tmp_path / "tts-venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_bytes(b"")
    return py


def test_aux_probe_fixes_half_w2v_and_respects_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """w2v-bert 半截目录要被按权重判出来并续传（只判目录非空 = 永远补不上）；
    子进程要拿到国内镜像兜底，否则判直连的机器 4.4GB 拉不完——先超时、再永久不可用。"""
    seen: dict[str, Any] = {}

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeAuxProc:
        seen["cmd"] = cmd
        seen["env"] = kwargs.get("env")
        return _FakeAuxProc([">> 辅助模型就绪"], 0)

    monkeypatch.setattr(mod, "_AUX_READY", False)
    monkeypatch.setattr(mod, "_venv_python", lambda: _fake_venv(tmp_path))
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    monkeypatch.setenv("HF_ENDPOINT", "")

    mod._ensure_aux_models(tmp_path / "models")

    probe = seen["cmd"][2]
    assert "model.safetensors" in probe and "pytorch_model.bin" in probe
    assert "os.path.isdir(w2v) and os.listdir(w2v)" in probe, "半截目录必须按权重判"
    assert seen["env"]["HF_ENDPOINT"] == mod._HF_MIRROR
    assert mod._AUX_READY is True


def test_aux_probe_failure_keeps_the_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """补齐失败要把子进程最后几行原文抛出来：网络/证书/源站问题各不相同。"""
    monkeypatch.setattr(mod, "_AUX_READY", False)
    monkeypatch.setattr(mod, "_venv_python", lambda: _fake_venv(tmp_path))
    monkeypatch.setattr(
        mod.subprocess,
        "Popen",
        lambda *a, **k: _FakeAuxProc(["SSLError: CERTIFICATE_VERIFY_FAILED"], 2),
    )

    with pytest.raises(RuntimeError, match="CERTIFICATE_VERIFY_FAILED"):
        mod._ensure_aux_models(tmp_path / "models")
    assert mod._AUX_READY is False, "失败不能置就绪，否则这一进程再也不补"


def test_aux_probe_runs_once_per_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """并行槽位/多槽自检会同时进这里：锁 + 缓存只允许跑一次，不许并发拉两份 4.4GB。"""
    calls: list[int] = []

    def fake_popen(*_a: Any, **_k: Any) -> _FakeAuxProc:
        calls.append(1)
        threading.Event().wait(0.05)
        return _FakeAuxProc([], 0)

    monkeypatch.setattr(mod, "_AUX_READY", False)
    monkeypatch.setattr(mod, "_venv_python", lambda: _fake_venv(tmp_path))
    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)

    threads = [
        threading.Thread(target=mod._ensure_aux_models, args=(tmp_path / "models",))
        for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(calls) == 1
