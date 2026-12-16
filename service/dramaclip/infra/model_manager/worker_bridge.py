"""venv worker 进程桥：本地智能运行环境解释器 + 逐行 JSON 协议的通用会话。

消费者（funasr ASR / kokoro TTS / 后续 torch 系）各自提供自包含 worker 脚本
（venv 进程不能 import dramaclip），本桥只管：spawn、就绪握手、按 id 配对的
请求应答、进程回收。协议约定见各 worker 文件头（与 indextts_worker 同构：
fd 1 换 stderr 保 JSON 通道、ready 行、{"id","ok",...} 应答）。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

#: 就绪握手含模型加载（funasr/kokoro 冷启实测数十秒），与 indextts2 同宽。
_LAUNCH_TIMEOUT_S = 600.0
#: 单请求应答看门狗：CPU 档长音频推理可达分钟级；超时杀进程而非永久持锁。
_REQUEST_TIMEOUT_S = 900.0

_ACTIVE_WORKERS: list[VenvWorker] = []
_ACTIVE_LOCK = threading.Lock()


class WorkerStartupError(RuntimeError):
    """worker 进程没能进入 ready：依赖/脚本/模型加载失败，整批分析应立即停。"""


class WorkerWatchdogTimeout(RuntimeError):
    """worker 在读 ready/应答时挂死，已被共享看门狗杀死。"""

    def __init__(self, timeout_s: float, what: str, label: str) -> None:
        super().__init__(
            f"{label} worker {what}超时/无应答"
            f"（{timeout_s:.0f}s 看门狗已杀进程，消费方可重建）"
        )


def readline_with_watchdog(
    proc: subprocess.Popen[str], timeout_s: float, what: str, label: str
) -> str:
    """所有 venv worker 共用的行读取：超时杀进程，让阻塞 readline 以 EOF 返回。"""
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        # 进程恰好先行退出时，readline 仍会以 EOF 返回
        with contextlib.suppress(OSError):
            proc.kill()

    timer = threading.Timer(timeout_s, _kill)
    timer.daemon = True
    timer.start()
    try:
        stdout = proc.stdout
        assert stdout is not None
        line = stdout.readline()
    finally:
        timer.cancel()
    if timed_out.is_set():
        raise WorkerWatchdogTimeout(timeout_s, what, label)
    return line


@dataclass(frozen=True)
class RuntimeHome:
    """worker 归属的隔离运行环境：解释器怎么取、解释器不在时说什么。

    缺省（不传）是配音/转写共用的 tts-venv。配乐是另一份 venv（music-venv，ACE-Step
    只装在那里），由消费方自带取法——配乐 worker 此前走缺省取法，被 tts-venv 的解释器
    拉起：没装配音运行环境时报「本地配音…去配音页修」，装了则因那里没有 acestep 而
    启动失败，装完配乐运行环境、下完模型点生成照样出不了曲（2026-12-08 打桩截启动
    参数实锤）。
    """

    python: Callable[[], Path]
    missing: Callable[[Path], str]


class VenvWorker:
    """一行请求一行应答的 venv worker 会话；单 worker 串行（模型推理本就不可并发）。"""

    def __init__(
        self, worker_src: Path, config: dict[str, Any], *, home: RuntimeHome | None = None
    ) -> None:
        self._worker_src = worker_src
        self._config = config
        self._home = home
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.ready: dict[str, Any] | None = None

    @property
    def proc(self) -> subprocess.Popen[str] | None:
        return self._proc

    def start(self) -> dict[str, Any]:
        from dramaclip.infra import runtime_copy
        from dramaclip.infra.model_manager import tts_runtime
        from dramaclip.infra.paths import resolve_data_dir

        if self._home is not None:
            py = self._home.python()
            if not py.is_file():
                raise RuntimeError(self._home.missing(py))
        else:
            py = tts_runtime.venv_python(resolve_data_dir())
        if not py.is_file():
            # 修法的落点按 worker 归属域定：这条文案会被用户直接读到，把他送去
            # 配音页找一个识别用的按钮，等于没修。
            where = (
                runtime_copy.WHERE_ASR
                if "funasr" in self._worker_src.name
                else runtime_copy.WHERE_TTS
            )
            engine = "本地转写" if where == runtime_copy.WHERE_ASR else "本地配音"
            raise RuntimeError(
                runtime_copy.missing_runtime(
                    engine,
                    where=where,
                    detail=runtime_copy.missing_venv_detail(py),
                    venv_python=py,
                )
            )
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - 固定解释器固定脚本
                [str(py), str(self._worker_src), json.dumps(self._config, ensure_ascii=False)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                # 协议是 UTF-8，父进程写 UTF-8；子进程 stdin/stdout 默认走
                # 系统 ANSI 代码页（中文 Windows 是 GBK），中文会被解成鬼字。
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise WorkerStartupError(f"运行环境 worker 启动失败（可重装修复）: {exc}") from exc
        self._stderr_thread = threading.Thread(
            target=self._pump_stderr,
            name=f"venv-worker-stderr-{self._worker_src.stem}",
            daemon=True,
        )
        self._stderr_thread.start()
        try:
            ready = self._readline(_LAUNCH_TIMEOUT_S)
        except RuntimeError as exc:
            self.close()
            detail = self._stderr_detail()
            if detail:
                raise WorkerStartupError(f"worker 启动失败：{exc}；{detail}") from exc
            raise WorkerStartupError(f"worker 启动失败：{exc}") from exc
        if ready is None or not ready.get("ready"):
            ready_detail = str((ready or {}).get("error") or "").strip()
            self.close()
            stderr_detail = self._stderr_detail()
            detail = ready_detail or stderr_detail
            if not detail:
                detail = "venv 依赖不完整可重装修复"
            raise WorkerStartupError(f"worker 启动失败：{detail}")
        self.ready = ready
        return ready

    def _pump_stderr(self) -> None:
        proc = self._proc
        stderr = getattr(proc, "stderr", None)
        if stderr is None:
            return
        for raw in stderr:
            line = raw.rstrip()
            if line:
                self._stderr_tail.append(line)

    def _stderr_detail(self) -> str:
        thread = self._stderr_thread
        if thread is not None:
            thread.join(timeout=2)
        return "\n".join(self._stderr_tail)[-1200:]

    def _readline(self, timeout_s: float) -> dict[str, Any] | None:
        """带看门狗的行读取：worker 卡死时超时杀进程，锁与调用链得以释放。

        此前 readline 无超时：一次推理挂死 = 所有后续请求在 self._lock 上
        永久排队、分析闸位被占死，服务 ping 正常却不可用。报错文案必须带
        「意外退出」——transcriber 的就地重生以该子串为唯一触发，改措辞会
        断掉 ASR 的自愈链。
        """
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        try:
            line = readline_with_watchdog(proc, timeout_s, "应答", "venv")
        except WorkerWatchdogTimeout as exc:
            raise RuntimeError(
                f"worker 应答超时（意外退出：{timeout_s:.0f}s 看门狗已杀进程，"
                "消费方可就地重生重试）"
            ) from exc
        if not line:
            return None
        try:
            value = json.loads(line)
        except ValueError:
            return None
        return dict(value) if isinstance(value, dict) else None

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None
        with self._lock:
            req_id = uuid.uuid4().hex
            # 写前探活：worker 进程已死时 stdin.write 抛的是裸 OSError
            # （[Errno 22]/broken pipe），调用方拿到的是天书——先探活给人话。
            if self._proc.poll() is not None:
                raise RuntimeError("worker 意外退出（可重装修复运行环境）")
            self._proc.stdin.write(
                json.dumps({"id": req_id, **payload}, ensure_ascii=False) + "\n"
            )
            self._proc.stdin.flush()
            while True:
                msg = self._readline(_REQUEST_TIMEOUT_S)
                if msg is None:
                    raise RuntimeError("worker 意外退出（可重装修复运行环境）")
                if msg.get("id") != req_id:
                    continue  # 应答严格按 id 配对；异 id 只可能是残留，跳过
                return msg

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001 - 收尾尽力而为，等不到就强杀
            proc.kill()
        thread = self._stderr_thread
        if thread is not None:
            thread.join(timeout=2)
        stderr = getattr(proc, "stderr", None)
        if stderr is not None:
            with contextlib.suppress(OSError):
                stderr.close()


def register_venv_worker(worker: VenvWorker) -> None:
    """把调用方自管的 VenvWorker 入退出回收注册表（自管 start 时序的消费者用）。"""
    with _ACTIVE_LOCK:
        _ACTIVE_WORKERS.append(worker)


def unregister_venv_worker(worker: VenvWorker) -> None:
    """引擎显式退役后移出退出注册表；幂等，不影响全局 shutdown。"""
    with _ACTIVE_LOCK:
        if worker in _ACTIVE_WORKERS:
            _ACTIVE_WORKERS.remove(worker)


def spawn_venv_worker(
    worker_src: Path, config: dict[str, Any], *, home: RuntimeHome | None = None
) -> VenvWorker:
    """一步到位：构造 + 入册 + start（就绪握手）+ 返回。"""
    worker = VenvWorker(worker_src, config, home=home)
    register_venv_worker(worker)
    worker.start()
    return worker


def shutdown_venv_workers() -> None:
    """service_app 退出钩子：回收全部 venv worker（防孤儿占模型内存）。"""
    with _ACTIVE_LOCK:
        workers = _ACTIVE_WORKERS[:]
        _ACTIVE_WORKERS.clear()
    for worker in workers:
        worker.close()
    with _REAPER_LOCK:
        reapers = _PROCESS_REAPERS[:]
    for reaper in reapers:
        reaper()


# 自管子进程的引擎桥（tts local_bridge 等，不经 VenvWorker 会话）在首次 spawn 时
# 登记收尸回调——不登记的桥没人收，Windows 上优雅退出会留占着模型内存的孤儿进程
#（cosyvoice 的收尸函数全仓无人调用的实锤，2026-11-28 桥单源批钉住）。
_PROCESS_REAPERS: list[Callable[[], None]] = []
_REAPER_LOCK = threading.Lock()


def register_process_reaper(shutdown: Callable[[], None]) -> None:
    """登记一个「收走自管子进程」的回调；shutdown_venv_workers 一并执行。

    回调必须幂等（同一桥可能既被登记收割又被引擎模块显式关闭，重复收不炸）。"""
    with _REAPER_LOCK:
        if shutdown not in _PROCESS_REAPERS:
            _PROCESS_REAPERS.append(shutdown)
