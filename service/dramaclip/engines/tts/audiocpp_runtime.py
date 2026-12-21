"""audio.cpp 本地服务托管：按已装变体生成 server.json、选端口、拉起并等 /health。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dramaclip.infra import compute, gpu, process_guard
from dramaclip.infra.model_manager import audio_assets
from dramaclip.infra.openai_http import json_body

#: TTS 目录名即 audio.cpp 家族名；每族一个子目录，放本链路要用的 GGUF
FAMILIES: tuple[str, ...] = (
    "index_tts2",
    "qwen3_tts",
    "kokoro_tts",
    "cosyvoice3",
    "ming3_tts",
    "voxcpm2",
    "moss_tts_local",
    "fireredtts3",
)
#: 人声分离候选家族，目录同样按家族名组织
SEP_FAMILIES: tuple[str, ...] = (
    "htdemucs",
    "mel_band_roformer",
    "htdemucs_6stems",
    "bs_roformer",
    "mossformer2",
)
#: 识别候选的组合目录（models/asr/audiocpp/<目录名>）→（audio.cpp 家族, 服务器任务）。
#: 目录名即服务器配置里的模型 id：同一家族有多档（Qwen3-ASR 0.6B/1.7B）时各占一个目录。
#: 对齐模型（qwen3_forced_aligner）不常驻宿主，由转写引擎按需单独起服务。
ASR_DIRS: dict[str, tuple[str, str]] = {
    "moss_transcribe_diarize": ("moss_transcribe_diarize", "asr"),
    "vibevoice_asr": ("vibevoice_asr", "asr"),
    "cohere_asr2": ("cohere_asr2", "asr"),
    "sense_asr": ("sense_asr", "asr"),
    "qwen3_asr_1.7b": ("qwen3_asr", "asr"),
    "qwen3_asr_0.6b": ("qwen3_asr", "asr"),
    "nemotron_3_diar": ("nemotron_3_diar", "diar"),
    "fun_asr_nano": ("fun_asr_nano", "asr"),
}
TASK_FAMILIES: dict[str, tuple[str, ...]] = {
    "tts": FAMILIES,
    "sep": SEP_FAMILIES,
    "music": ("ace_step", "stable_audio"),
}
#: 模型目录按能力命名；audio.cpp server 的音乐生成任务名是 gen。
_SERVER_TASKS = {"music": "gen"}
#: 同一家族同时留多档权重时，ACE-Step 默认用已验证的 q8 档。
_FAMILY_MODEL_TOKENS = {"ace_step": ("q8_0", "bf16")}

_HEALTH_TIMEOUT_S = 60.0
_STOP_GRACE_S = 10.0

_VARIANT_BACKENDS: dict[str, str] = {
    "cuda133": "cuda",
    "cuda124": "cuda",
    "vulkan": "vulkan",
    "cpu": "cpu",
}

#: 子进程日志保留的尾部字符数；崩溃时随错误上抛，避免原生错误被 DEVNULL 吞掉。
_LOG_TAIL_CHARS = 2000

#: 日志命中这些特征时，给用户一条可操作的归因，而不是只抛退出码。
_LOG_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("no kernel image", "compute capability", "cuda error: no kernel"),
        (
            "当前 GPU 与已安装的 CUDA 运行时不兼容（常见于较老的 Maxwell 架构显卡）。"
            "可在「引擎 → 配音 TTS → 计算设备」改为 CPU，或改装 Vulkan 变体使用另一块显卡。"
        ),
    ),
    (
        ("could not load espeak", "espeak-ng"),
        "缺少 eSpeak-ng 运行库或语音数据（AUDIOCPP_ESPEAK_LIBRARY / AUDIOCPP_ESPEAK_DATA）。",
    ),
    (
        ("out of memory", "cuda out of memory", "vulkan out of memory"),
        "显存不足：可改用 CPU、关闭其它占用显存的程序，或换用更小的量化模型。",
    ),
)


def _espeak_library_name() -> str:
    if sys.platform.startswith("win"):
        return "espeak-ng.dll"
    if sys.platform == "darwin":
        return "libespeak-ng.dylib"
    return "libespeak-ng.so"


def _loader_espeak_paths() -> tuple[Path | None, Path | None]:
    """从 Python 依赖 espeakng_loader 取原生库与数据目录；缺失时返回空。"""
    try:
        import espeakng_loader
    except Exception:  # noqa: BLE001 - 该包是可选的音素化来源，缺了交给 server 自行查找
        return None, None
    lib = data = None
    try:
        candidate = Path(espeakng_loader.get_library_path())
        if candidate.is_file():
            lib = candidate
    except Exception:  # noqa: BLE001
        lib = None
    try:
        candidate = Path(espeakng_loader.get_data_path())
        if candidate.is_dir():
            data = candidate
    except Exception:  # noqa: BLE001
        data = None
    return lib, data


def espeak_native_paths(
    data_dir: Path,
    *,
    loader_paths: Callable[[], tuple[Path | None, Path | None]] | None = None,
) -> tuple[Path | None, Path | None]:
    """eSpeak 库/数据路径：优先随 audio.cpp 工具目录分发，其次 Python 包。

    工具目录允许只带其中一样（例如只放 dll，数据复用 Python 包），因此两项分别回退。
    """
    tool_dir = audio_assets.tool_dir(data_dir)
    lib_path = tool_dir / _espeak_library_name()
    data_path = tool_dir / "espeak-ng-data"
    lib: Path | None = lib_path if lib_path.is_file() else None
    data: Path | None = data_path if data_path.is_dir() else None
    if lib is None or data is None:
        loader_lib, loader_data = (
            loader_paths() if loader_paths is not None else _loader_espeak_paths()
        )
        if lib is None:
            lib = loader_lib
        if data is None:
            data = loader_data
    return lib, data


def apply_espeak_env(
    env: dict[str, str],
    data_dir: Path,
    *,
    paths: tuple[Path | None, Path | None] | None = None,
) -> dict[str, str]:
    """把 eSpeak 路径写进子进程环境；已显式设置的变量不覆盖。"""
    lib, data = paths if paths is not None else espeak_native_paths(data_dir)
    if lib is not None and not env.get("AUDIOCPP_ESPEAK_LIBRARY"):
        env["AUDIOCPP_ESPEAK_LIBRARY"] = str(lib)
    if data is not None and not env.get("AUDIOCPP_ESPEAK_DATA"):
        env["AUDIOCPP_ESPEAK_DATA"] = str(data)
    return env


def diagnose_log_tail(tail: str) -> str:
    """从 server 日志尾部识别已知原生故障，返回可操作提示；无命中返回空串。"""
    lowered = tail.lower()
    for needles, hint in _LOG_HINTS:
        if any(needle in lowered for needle in needles):
            return hint
    return ""


def format_server_exit(
    phase: str,
    code: int | None,
    log_path: Path | None,
    tail: str,
) -> str:
    """组装子进程退出错误：退出码 + 归因提示 + 日志位置与尾部。"""
    head = f"audiocpp_server {phase}"
    if code is not None:
        head += f"，退出码 {code}"
    lines = [head]
    hint = diagnose_log_tail(tail)
    if hint:
        lines.append(hint)
    if log_path is not None:
        lines.append(f"完整日志：{log_path}")
    tail = tail.strip()
    if tail:
        lines.append(f"日志尾部：\n{tail[-_LOG_TAIL_CHARS:]}")
    return "\n".join(lines)


@dataclass(frozen=True)
class AudiocppModel:
    """注册进 audio.cpp 服务配置的一条模型项。"""

    id: str
    family: str
    path: Path
    task: str = "tts"
    mode: str = "offline"


def _first_gguf(folder: Path, family: str = "") -> Path | None:
    """目录里取一份 GGUF：排序第一份，或家族指定优先档位的那份。"""
    if not folder.is_dir():
        return None
    ggufs = sorted(p for p in folder.rglob("*.gguf") if p.is_file())
    if not ggufs:
        return None
    for token in _FAMILY_MODEL_TOKENS.get(family, ()):
        preferred = next((p for p in ggufs if token in p.name.lower()), None)
        if preferred is not None:
            return preferred
    return ggufs[0]


def discover_models(
    model_dir: Path, *, families: Sequence[str] = FAMILIES
) -> dict[str, Path]:
    """扫模型目录：家族子目录里取排序第一的 GGUF，没有的家族不进表。"""
    found: dict[str, Path] = {}
    if not model_dir.is_dir():
        return found
    for family in families:
        path = _first_gguf(model_dir / family, family)
        if path is not None:
            found[family] = path
    return found


def discover_host_models(data_dir: Path) -> list[AudiocppModel]:
    """汇总各能力目录下已安装的 audio.cpp 模型，供单服务统一注册。"""
    models_root = data_dir / "models"
    entries: list[AudiocppModel] = []
    used_ids: set[str] = set()
    for task, families in TASK_FAMILIES.items():
        for family, path in discover_models(
            models_root / task / "audiocpp", families=families
        ).items():
            model_id = family if family not in used_ids else f"{task}:{family}"
            used_ids.add(model_id)
            entries.append(
                AudiocppModel(
                    id=model_id,
                    family=family,
                    path=path,
                    task=_SERVER_TASKS.get(task, task),
                )
            )
    asr_root = models_root / "asr" / "audiocpp"
    for dname, (family, task) in ASR_DIRS.items():
        gguf = _first_gguf(asr_root / dname)
        if gguf is None:
            continue
        model_id = dname if dname not in used_ids else f"asr:{dname}"
        used_ids.add(model_id)
        entries.append(AudiocppModel(id=model_id, family=family, path=gguf, task=task))
    return entries


#: 强信号：可直接归因于 GPU 原生后端（架构不兼容/显存/驱动/设备丢失）。
_GPU_NATIVE_NEEDLES: tuple[str, ...] = (
    "no kernel image",
    "compute capability",
    "cuda error",
    "ggml-cuda",
    "cublas",
    "cudnn",
    "out of memory",
    "cuda oom",
    "device lost",
    "device removed",
    "vulkan device",
    "vulkan error",
    "ggml_vulkan",
    "hip error",
    "rocm",
)

#: 弱信号：进程在请求期崩溃或连接被重置。只有在没有明确非设备原因时，才当作 GPU 兼容
#: 问题换 CPU 兜底（缺音素库/模型损坏/参数错误同样会让进程退出，但换设备修不好）。
_PROCESS_CRASH_NEEDLES: tuple[str, ...] = (
    "进程退出",
    "提前退出",
    "远程主机强迫关闭",
    "winerror 10054",
    "connection reset",
    "connection aborted",
    "connection refused",
    "broken pipe",
)

#: 排除项：这些错误源于前端依赖、模型文件或请求本身，CPU 也会复现，不应触发降级/熔断。
_NON_DEVICE_NEEDLES: tuple[str, ...] = (
    "espeak",
    "phonem",
    "g2p",
    "tokenizer",
    "vocab",
    "cmn_dict",
    "invalid argument",
    "bad request",
    "validation error",
    "unprocessable",
    "empty audio",
    "空音频",
    "音色",
    "voice not found",
    "unauthorized",
    "forbidden",
    "api key",
    "failed to load model",
    "model file",
    "invalid magic",
    "model metadata",
    "no such file",
)

#: 数据目录 → 已被本进程证实不可用的 GPU 后端及原因。进程内熔断：重启应用后允许再试
#: 一次（驱动/运行时可能已更新），但同一进程不反复撞同一个坏后端。
_GPU_DISABLED: dict[str, dict[str, str]] = {}
_GPU_DISABLED_LOCK = threading.Lock()


def _gpu_key(data_dir: Path, backend: str) -> str:
    try:
        root = str(Path(data_dir).resolve())
    except OSError:
        root = str(data_dir)
    return f"{root}|{backend}"


def mark_gpu_incompatible(data_dir: Path, backend: str, reason: str) -> None:
    """记录某数据目录下的 GPU 后端在本进程内不可用，后续 auto 解析直接落 CPU。"""
    if not backend or backend == "cpu":
        return
    key = _gpu_key(data_dir, backend)
    text = (reason or "").strip()
    with _GPU_DISABLED_LOCK:
        _GPU_DISABLED[key] = {"backend": backend, "reason": text[:500]}


def gpu_disabled_reason(data_dir: Path, backend: str) -> str:
    key = _gpu_key(data_dir, backend)
    with _GPU_DISABLED_LOCK:
        item = _GPU_DISABLED.get(key)
    return item["reason"] if item else ""


def reset_gpu_compatibility(data_dir: Path | None = None) -> None:
    """清除 GPU 熔断记录（测试隔离 / 显式重试 GPU 时使用）。"""
    with _GPU_DISABLED_LOCK:
        if data_dir is None:
            _GPU_DISABLED.clear()
        else:
            root = str(Path(data_dir).resolve())
            for key in [k for k in _GPU_DISABLED if k.startswith(f"{root}|")]:
                _GPU_DISABLED.pop(key, None)


def is_gpu_backend_failure(error: BaseException | str) -> bool:
    """错误是否属于可换 CPU 兜底的 GPU/进程崩溃类。

    明确的 GPU 原生错误直接成立；否则需命中进程崩溃弱信号，且不能是缺音素库、模型
    文件或请求参数等换 CPU 同样会复现的非设备原因。
    """
    text = str(error).lower()
    if any(needle in text for needle in _GPU_NATIVE_NEEDLES):
        return True
    if any(needle in text for needle in _NON_DEVICE_NEEDLES):
        return False
    return any(needle in text for needle in _PROCESS_CRASH_NEEDLES)


def cpu_fallback_allowed(
    error: BaseException | str, *, requested: str, backend: str
) -> bool:
    """统一降级合同：仅 auto 请求、当前确为非 CPU 后端、且错误可归因于后端崩溃时允许。

    显式 gpu 是算力承诺（见 compute 模块），不静默改道；CPU 已无更低档；缺音素库、
    参数非法、空音频等业务错误换 CPU 也会失败，不浪费一次大模型重载。
    """
    if compute.normalize_requested(requested) != "auto":
        return False
    if not backend or backend == "cpu":
        return False
    return is_gpu_backend_failure(error)


def backend_for(data_dir: Path, requested: str) -> tuple[str, str]:
    """(audio.cpp 后端, 原因)：按已装变体的能力兑现 auto / gpu / cpu。"""
    intent = compute.normalize_requested(requested)
    if not audio_assets.installed(data_dir):
        raise RuntimeError("audio.cpp 运行时未安装：缺 audiocpp_server.exe / audiocpp_cli.exe")
    state = audio_assets.marker_state(data_dir)
    variant = state["variant"]
    backend = _VARIANT_BACKENDS.get(variant, "")
    if not backend:
        raise RuntimeError(f"audio.cpp 安装标记缺失或变体未知：{variant or '无'}")
    if intent in ("xpu", "dml"):
        raise compute.ComputeUnavailableError(
            f"audio.cpp 不支持 {intent}（可用 auto / gpu / cpu）"
        )
    if intent == "cpu":
        return "cpu", "显式指定 CPU"
    if intent == "gpu" and backend == "cpu":
        raise compute.ComputeUnavailableError("audio.cpp 请求 gpu，但已装的是 CPU 档")
    if intent == "auto" and backend != "cpu":
        disabled_reason = gpu_disabled_reason(data_dir, backend)
        if disabled_reason:
            return "cpu", f"GPU 后端已自动降级为 CPU（{disabled_reason}）"
    return backend, f"已装 {variant} 档"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _normalize_models(
    models: dict[str, Path] | Sequence[AudiocppModel],
) -> list[AudiocppModel]:
    if isinstance(models, dict):
        return [
            AudiocppModel(id=family, family=family, path=path, task="tts")
            for family, path in models.items()
        ]
    return list(models)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    detail = exc.read().decode("utf-8", "replace")
    try:
        detail = str(json.loads(detail)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        detail = detail[:400]
    return detail


class AudiocppServer:
    """一只 audiocpp_server 子进程：首请求拉起、/health 就绪、close 收尸。"""

    def __init__(
        self,
        *,
        exe: Path,
        data_dir: Path,
        models: dict[str, Path] | Sequence[AudiocppModel],
        backend: str,
        threads: int | None = None,
        device_name: str = "",
    ) -> None:
        self._exe = exe
        self._data_dir = data_dir
        self._models = _normalize_models(models)
        self._backend = backend
        self._threads = (
            threads if threads is not None else min(8, max(2, (os.cpu_count() or 4) // 2))
        )
        self._device_name = device_name.strip()
        self._proc: subprocess.Popen[str] | None = None
        self._port = 0
        self._config: Path | None = None
        self._log_path: Path | None = None
        self._log_handle: Any = None

    @property
    def port(self) -> int:
        return self._port

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    def config_payload(self, port: int) -> dict[str, Any]:
        models: list[dict[str, Any]] = []
        for model in self._models:
            models.append({
                "id": model.id,
                "family": model.family,
                "path": str(model.path.resolve()),
                "task": model.task,
                "mode": model.mode,
            })
        payload: dict[str, Any] = {
            "host": "127.0.0.1",
            "port": port,
            "backend": self._backend,
            "threads": self._threads,
            "lazy_load": True,
            "max_loaded_models": 1,
            "ui": False,
            "models": models,
        }
        if self._backend != "cpu":
            if self._device_name:
                payload["device_name"] = self._device_name
            else:
                payload["device"] = 0
        return payload

    def ensure(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._proc is not None:
            # 上一次请求中进程崩溃：回收死进程与旧配置，落到下面的设备回退重新拉起，
            # 而不是让整个宿主在剩余生命周期里只抛“进程已退出”。
            self.close()
        attempts = [self._device_name, ""] if self._device_name else [""]
        for index, device_name in enumerate(attempts):
            self._device_name = device_name
            try:
                self._start()
                return
            except RuntimeError as exc:
                proc, self._proc = self._proc, None
                exited = proc is not None and proc.poll() is not None
                if proc is not None and not exited:
                    process_guard.stop(proc, grace_s=_STOP_GRACE_S)
                self._cleanup_config()
                self._close_log()
                if index == len(attempts) - 1 or not exited:
                    self._note_gpu_failure(str(exc))
                    raise

    def _child_env(self) -> dict[str, str]:
        return apply_espeak_env(os.environ.copy(), self._data_dir)

    def _close_log(self) -> None:
        handle, self._log_handle = self._log_handle, None
        if handle is not None:
            try:
                handle.flush()
                handle.close()
            except OSError:
                pass

    def _log_tail(self) -> str:
        path = self._log_path
        if path is None or not path.is_file():
            return ""
        try:
            with path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - _LOG_TAIL_CHARS * 4))
                raw = handle.read()
        except OSError:
            return ""
        return raw.decode("utf-8", "replace")[-_LOG_TAIL_CHARS:]

    def _note_gpu_failure(self, message: str) -> None:
        """观测到 GPU 后端致命错误时写入进程内熔断；CPU 或业务错误不记录。"""
        if self._backend and self._backend != "cpu" and is_gpu_backend_failure(message):
            mark_gpu_incompatible(self._data_dir, self._backend, message)

    def _request_io_message(self, phase: str, exc: Exception) -> str:
        """请求连接失败时，若子进程已死则附上退出码与日志尾部并回收，否则保留网络错误。"""
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            code = proc.poll()
            tail = self._log_tail()
            log_path = self._log_path
            self.close()
            message = format_server_exit(f"{phase}过程中进程退出", code, log_path, tail)
        else:
            message = f"audio.cpp {phase}失败：{exc}"
        self._note_gpu_failure(message)
        return message

    def _start(self) -> None:
        port = _free_port()
        config_dir = self._data_dir / "cache" / "audiocpp"
        config_dir.mkdir(parents=True, exist_ok=True)
        config = config_dir / f"server-{port}.json"
        config.write_text(
            json.dumps(self.config_payload(port), ensure_ascii=False, indent=1), encoding="utf-8"
        )
        self._port = port
        self._config = config
        log_path = self._data_dir / "logs" / f"audiocpp-server-{port}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_path = log_path
        log_handle = log_path.open("a", encoding="utf-8", errors="replace")
        self._log_handle = log_handle
        log_handle.write(
            f"\n===== audiocpp_server 启动 {time.strftime('%Y-%m-%d %H:%M:%S')} "
            f"port={port} backend={self._backend} "
            f"device={self._device_name or 0} models={len(self._models)} =====\n"
        )
        log_handle.flush()
        try:
            self._proc = subprocess.Popen(  # noqa: S603
                [str(self._exe), "--config", str(config)],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                env=self._child_env(),
                cwd=str(self._exe.parent),
                text=True,
            )
        except OSError as exc:
            self._close_log()
            self._config = None
            config.unlink(missing_ok=True)
            raise RuntimeError(f"拉起 audiocpp_server 失败: {exc}") from exc
        process_guard.bind_to_parent(self._proc)
        self._wait_healthy()

    def _wait_healthy(self) -> None:
        deadline = time.monotonic() + _HEALTH_TIMEOUT_S
        while time.monotonic() < deadline:
            proc = self._proc
            if proc is None:
                return
            code = proc.poll()
            if code is not None:
                tail = self._log_tail()
                log_path = self._log_path
                self._cleanup_config()
                self._close_log()
                raise RuntimeError(format_server_exit("启动后提前退出", code, log_path, tail))
            try:
                with urllib.request.urlopen(f"{self.base_url}/health", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                time.sleep(0.3)
        tail = self._log_tail()
        log_path = self._log_path
        self.close()
        raise RuntimeError(
            format_server_exit(
                f"{_HEALTH_TIMEOUT_S:.0f}s 内未就绪", None, log_path, tail
            )
        )

    def request_speech(self, payload: dict[str, Any], *, timeout: float = 600.0) -> bytes:
        self.ensure()
        request = urllib.request.Request(
            f"{self.base_url}/v1/audio/speech",
            data=json_body(payload),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                return bytes(resp.read())
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"audio.cpp 合成失败（HTTP {exc.code}）：{_error_detail(exc)}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(self._request_io_message("语音请求", exc)) from exc

    def request_task(
        self, model_id: str, request: dict[str, Any], *, timeout: float = 600.0
    ) -> dict[str, Any]:
        self.ensure()
        payload = {"model": model_id, "request": request}
        http_request = urllib.request.Request(
            f"{self.base_url}/v1/tasks/run",
            data=json_body(payload),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(http_request, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"audio.cpp 任务失败（HTTP {exc.code}）：{_error_detail(exc)}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(self._request_io_message("任务请求", exc)) from exc
        if not isinstance(data, dict):
            raise RuntimeError("audio.cpp 任务返回格式异常")
        error = data.get("error")
        if isinstance(error, dict):
            raise RuntimeError(f"audio.cpp 任务失败：{error.get('message') or error}")
        return data

    def _cleanup_config(self) -> None:
        config, self._config = self._config, None
        if config is not None:
            config.unlink(missing_ok=True)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        process_guard.stop(proc, grace_s=_STOP_GRACE_S)
        self._cleanup_config()
        self._close_log()


_HOSTS: dict[tuple[str, str, str], AudiocppHost] = {}
_HOSTS_LOCK = threading.Lock()


@dataclass
class AudiocppHost:
    """按数据目录复用的 audio.cpp 服务租约；所有租约释放后才真正停进程。"""

    data_dir: Path
    backend: str
    requested: str = "auto"
    reason: str = ""
    music_model: Path | None = None
    _leases: int = field(default=1, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    _server: AudiocppServer | None = field(default=None, init=False, repr=False)
    _signature: tuple[tuple[str, str, str, str], ...] = field(
        default=(), init=False, repr=False
    )
    _lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False
    )
    _io_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    def ensure(self) -> AudiocppServer:
        with self._lock:
            if self._closed:
                raise RuntimeError("audio.cpp 宿主已关闭")
            models = discover_host_models(self.data_dir)
            if self.music_model is not None:
                models = [
                    item
                    for item in models
                    if not (item.family == "ace_step" and item.task == "gen")
                ]
                models.append(
                    AudiocppModel(
                        id="ace_step",
                        family="ace_step",
                        path=self.music_model,
                        task="gen",
                    )
                )
            signature = tuple(
                (item.id, item.family, str(item.path), item.task) for item in models
            )
            if self._server is not None and signature != self._signature:
                self._server.close()
                self._server = None
            if self._server is None:
                self._signature = signature
                device_name = (
                    gpu.preferred_adapter_name(gpu.snapshot(), backend=self.backend)
                    if self.backend != "cpu"
                    else ""
                )
                self._server = AudiocppServer(
                    exe=audio_assets.server_exe(self.data_dir),
                    data_dir=self.data_dir,
                    models=models,
                    backend=self.backend,
                    device_name=device_name,
                )
            return self._server

    def request_speech(self, payload: dict[str, Any], *, timeout: float = 600.0) -> bytes:
        with self._io_lock:
            return self.ensure().request_speech(payload, timeout=timeout)

    def request_task(
        self, model_id: str, request: dict[str, Any], *, timeout: float = 600.0
    ) -> dict[str, Any]:
        with self._io_lock:
            return self.ensure().request_task(model_id, request, timeout=timeout)

    def release(self) -> None:
        key = _host_key(self.data_dir, self.backend, self.music_model)
        with _HOSTS_LOCK:
            if self._closed:
                return
            self._leases -= 1
            if self._leases > 0:
                return
            self._closed = True
            if _HOSTS.get(key) is self:
                _HOSTS.pop(key, None)
        self.close()

    def close(self) -> None:
        with self._lock:
            server, self._server = self._server, None
        if server is not None:
            server.close()


def _host_key(
    data_dir: Path, backend: str, music_model: Path | None
) -> tuple[str, str, str]:
    model_key = str(music_model.resolve()) if music_model is not None else ""
    return (str(data_dir.resolve()), backend, model_key)


def acquire_host(
    data_dir: Path,
    backend: str,
    *,
    requested: str = "auto",
    reason: str = "",
    music_model: Path | None = None,
) -> AudiocppHost:
    """取同目录同后端共享的宿主，并增加一个租约。

    配乐不同精度档位使用同一 family 但不同权重文件；把选中的路径放进宿主键与
    配置，避免切换 Q8/BF16 时复用带旧权重的服务进程。
    """
    key = _host_key(data_dir, backend, music_model)
    with _HOSTS_LOCK:
        host = _HOSTS.get(key)
        if host is None or host._closed:
            host = AudiocppHost(
                data_dir=data_dir,
                backend=backend,
                requested=requested,
                reason=reason,
                music_model=music_model,
            )
            _HOSTS[key] = host
        else:
            host._leases += 1
        return host
