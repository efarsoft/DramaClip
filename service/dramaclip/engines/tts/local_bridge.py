"""本地 TTS worker 进程桥单源：常驻 worker + 行 JSON 协议的一生（cosyvoice/indextts2）。

为什么收这里：两引擎各自维护一份逐行同形的一生（spawn/就绪握手/一问一答/退出收尸/
分块拼接）。看门狗修复（worker 卡死 → IO 锁永久排队，服务 ping 正常但合成全链锁死）
当年只落了 indextts2——cosyvoice 定义了超时常量却仍用裸 readline，同款暴露面一直
开着。收单源后看门狗/握手记账/收尸两引擎同时拥有。

状态语义：每个引擎模块持有一个 WorkerBridge 实例，进程与就绪行记账全是实例态——
factory 每次 new 引擎实例、worker 按引擎共享，与原模块级全局完全同构。

协议（两 worker 逐字同形）：就绪行 ``{"ready": true, ...}`` 只发一次，按进程对象身份
记账（respawn 出新对象天然重置）；请求 ``{"id","text","voice","out"}``；应答
``{"id","ok": true|false,"error"?}``。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess  # noqa: S404 - 固定解释器固定参数
import threading
import uuid
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.infra.model_manager import worker_bridge


class WorkerTransportError(RuntimeError):
    """worker 进程/管道已失效：调用方可丢弃旧进程并重建重试。"""


def concat_wav(parts: list[Path], out_path: Path) -> None:
    """同参 wav 按帧拼接（两 worker 都恒定单声道 16bit；采样率由引擎各自注释）。

    直接拼 PCM 帧不做 crossfade：块间 worker 自己落静音间隔（infer 默认参数），
    再叠 crossfade 反而削掉句间停顿。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as out_wav:
        params_set = False
        for part in parts:
            with wave.open(str(part), "rb") as in_wav:
                if not params_set:
                    out_wav.setnchannels(in_wav.getnchannels())
                    out_wav.setsampwidth(in_wav.getsampwidth())
                    out_wav.setframerate(in_wav.getframerate())
                    params_set = True
                out_wav.writeframes(in_wav.readframes(in_wav.getnframes()))


#: 落盘 mp3 的码率。2026-12-10 实测（同一段 22.05k 单声道 PCM 逐档编码后与源码
#: 求 SNR）：32k=12.6dB、64k=20.5dB、96k=23.8dB、128k=24.4dB——96k 已是这条
#: 22.05kHz 素材的收益拐点。此前短句走 worker 原生 mp3（32kbps，SNR 12.6dB），
#: 长文本走分块拼 PCM，同一部片子里两种音质交替，是最"闷、金属感"的一环。
_MP3_BITRATE_KBPS = 96
#: 对外只读别名：电平契约/停顿拼接那两处也要钉同一个码率（同一件事不留第二个数）。
MP3_BITRATE_KBPS = _MP3_BITRATE_KBPS


def finalize_audio(wav_path: Path, out_path: Path) -> None:
    """把合成出的 WAV 统一收口到目标文件：同容器直接搬，`.mp3` 目标按固定码率编码。

    为什么在引擎外面收口：worker/云端各自的落盘格式都不受我们控制（IndexTTS 的
    `infer` 见 `.mp3` 就自己编 32k，云端引擎按扩展名决定格式）。把「生成」与
    「交付格式」拆开，短句与长文本（分块拼接）才必然是同一个编码参数——否则
    分块产物的扩展名是 `.mp3`、内容却是 PCM（2026-12-10 实测 352.8kbps 裸 PCM），
    下游按扩展名判断格式的地方全会读错。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix != ".mp3":
        os.replace(wav_path, out_path)
        return
    tmp = out_path.with_name(f"{out_path.stem}.{uuid.uuid4().hex}.enc.mp3")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(wav_path),
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        f"{_MP3_BITRATE_KBPS}k",
        "-ac",
        "1",
        str(tmp),
    ]
    try:
        completed = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace")
        if completed.returncode != 0 or not tmp.is_file():
            detail = (completed.stderr or "").strip().splitlines()
            raise RuntimeError(
                "配音落盘编码失败（ffmpeg libmp3lame）："
                + ("; ".join(detail[-3:]) if detail else f"exit={completed.returncode}")
            )
        os.replace(tmp, out_path)
    finally:
        tmp.unlink(missing_ok=True)
    # 两个分支对源文件同一条语义：收口完成后源 WAV 不留（否则缓存目录里
    # 每段都多一份等长的无损副本，容量翻十倍，还会被“按扩展名找音频”的代码捡到）
    wav_path.unlink(missing_ok=True)


class WorkerBridge:
    """一个引擎的常驻 worker 会话：spawn/握手/一问一答/收尸，实例态即引擎态。"""

    def __init__(
        self,
        *,
        label: str,
        worker_src: Path,
        venv_python: Callable[[], Path],
        env: Callable[[], dict[str, str]],
        launch_timeout_s: float,
        synth_timeout_s: float,
        pre_spawn: Callable[[Path | None], None] | None = None,
    ) -> None:
        self._label = label
        self._worker_src = worker_src
        self._venv_python = venv_python
        self._env = env
        self._launch_timeout_s = launch_timeout_s
        self._synth_timeout_s = synth_timeout_s
        self._pre_spawn = pre_spawn
        self._lock = threading.Lock()
        # 共享 worker 的 stdin/stdout 一问一答整段持锁：试听（RPC 执行池）与出片
        # 任务的合成并发打同一进程时，无锁的 write/readline 会应答错配拿到别人的音频。
        self._io_lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._proc_device: str | None = None
        # 就绪行整个 worker 生命周期只发一次，按进程对象身份记账（respawn 天然重置；
        # 记在引擎实例上会让第二个实例永远挂在 readline——indextts2 踩过的坑）。
        self._hello: dict[subprocess.Popen[str], dict[str, Any]] = {}

    def ensure(
        self, models_dir: Path | None, device: str = "auto"
    ) -> subprocess.Popen[str]:
        with self._lock:
            if self._proc is not None:
                alive = self._proc.poll() is None
                if alive and device == self._proc_device:
                    return self._proc
                # 死进程/设备承诺变了：旧进程的就绪行随进程一起作废
                self._hello.pop(self._proc, None)
                if alive:
                    self._proc.terminate()
                self._proc = None
            if self._pre_spawn is not None:
                self._pre_spawn(models_dir)
            # device 交给 worker 内 torch 自检（老卡新栈无内核，载入才崩——最小
            # 运算探针失败即回 CPU）。stderr 走继承：加载诊断落进服务日志，不盲飞。
            self._proc = subprocess.Popen(  # noqa: S603 - 固定脚本固定参数
                [str(self._venv_python()), str(self._worker_src), str(models_dir), device],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env={**os.environ, **self._env()},
            )
            self._proc_device = device
            # 优雅退出路径（service_app 的 worker_bridge.shutdown_venv_workers）
            # 一并收走本桥——此前 cosyvoice 的收尸函数全仓无人调用，Windows 上
            # 留孤儿进程占着模型内存。登记一次即可，shutdown 幂等随便重入。
            worker_bridge.register_process_reaper(self.shutdown)
            return self._proc

    def shutdown(self) -> None:
        with self._io_lock:
            proc = self._proc
            self._proc = None
            self._proc_device = None
            if proc is not None:
                self._hello.pop(proc, None)
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def current_proc(self) -> subprocess.Popen[str] | None:
        return self._proc

    def hello_of(self, proc: subprocess.Popen[str]) -> dict[str, Any] | None:
        return self._hello.get(proc)

    def _discard_proc(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            self._hello.pop(proc, None)
            if self._proc is proc:
                self._proc = None
                self._proc_device = None

    def discard(self, proc: subprocess.Popen[str]) -> None:
        """丢弃已失效的旧进程；若仍活着则强杀，避免下一轮拿到同一坏句柄。"""
        self._discard_proc(proc)
        poll = getattr(proc, "poll", lambda: None)
        if poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()

    def _readline(
        self, proc: subprocess.Popen[str], timeout_s: float, what: str
    ) -> str:
        try:
            line = worker_bridge.readline_with_watchdog(
                proc, timeout_s, what, self._label
            )
        except worker_bridge.WorkerWatchdogTimeout:
            self._discard_proc(proc)
            raise
        if not line:
            self._discard_proc(proc)
            raise WorkerTransportError(
                f"{self._label} worker {what}无应答（进程已退出，"
                f"exit={proc.poll()}；当前请求可重建重试）"
            )
        return line

    def synth_one(
        self,
        proc: subprocess.Popen[str],
        text: str,
        ref: str,
        out_path: Path,
        *,
        extra: dict[str, object] | None = None,
    ) -> None:
        """送一个 job 给 worker 并等应答。整段持 IO 锁：一问一答中间不许插队。

        `extra` 是**引擎自己翻译好的可选参数**（IndexTTS 的 `emo_vector` /
        `duration_factor`，CosyVoice 的指令文本），桥只负责原样并入 job——桥不通
        语义，免得它变成第二个翻译层。不传的键不进 job：worker 据此区分「没要求」
        与「要求强度 0」，老 worker 缺键时行为也与现在一致。
        """
        with self._io_lock:
            if proc.stdin is None or proc.stdout is None:
                raise RuntimeError("worker 进程管道不可用")
            poll = getattr(proc, "poll", lambda: None)
            current = self._proc
            if poll() is not None or (current is not None and current is not proc):
                self._discard_proc(proc)
                raise WorkerTransportError(
                    f"{self._label} worker 进程已失效（exit={poll()}；当前请求可重建重试）"
                )
            hello = self._hello.get(proc)
            if hello is None:
                line = self._readline(proc, self._launch_timeout_s, "就绪握手")
                try:
                    hello = json.loads(line)
                except ValueError as exc:
                    self.discard(proc)
                    raise WorkerTransportError("worker 未返回可解析的就绪行") from exc
                if not hello.get("ready"):
                    raise RuntimeError(f"worker 启动失败：{hello.get('error', '未知原因')}")
                self._hello[proc] = hello
            request_id = uuid.uuid4().hex
            job: dict[str, object] = {
                "id": request_id, "text": text, "voice": ref, "out": str(out_path)
            }
            if extra:
                job.update({key: value for key, value in extra.items() if value is not None})
            try:
                proc.stdin.write(json.dumps(job, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except OSError as exc:
                self.discard(proc)
                raise WorkerTransportError(
                    f"{self._label} worker 请求写入失败（{type(exc).__name__}: {exc}；可重建重试）"
                ) from exc
            while True:
                line = self._readline(proc, self._synth_timeout_s, "合成应答")
                try:
                    reply = json.loads(line)
                except ValueError as exc:
                    self.discard(proc)
                    raise WorkerTransportError("worker 未返回可解析的合成应答") from exc
                if reply.get("id") != request_id:
                    continue  # 异 id 只可能是残留应答，跳过直到当前请求应答
                break
            if not reply.get("ok"):
                raise RuntimeError(f"{self._label} 合成失败：{reply.get('error', '未知错误')}")
