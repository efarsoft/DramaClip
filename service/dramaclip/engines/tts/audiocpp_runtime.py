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

from dramaclip.infra import compute, compute_budget, gpu, gpu_fuse, process_guard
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
    "dots_tts",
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
    "whisper_large_v3_turbo": ("crisperwhisper", "asr"),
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
    (
        ("non-empty models array", "models array", "ui_management", "config requires"),
        "语音服务本次没有可加载的模型（启动配置为空或非法）。这不是显卡不兼容："
        "请确认模型已下载完整，或重新安装语音运行时；切换 GPU/CPU 后端不会修复该问题。",
    ),
    (
        (
            "0xc000001d",
            "illegal instruction",
            "status_illegal_instruction",
            "0xc0000139",
            "entry point not found",
            "procedure not found",
        ),
        "语音运行时与本机指令集或动态库不兼容（如异常码 0xC000001D 非法指令、"
        "0xC0000139 入口缺失）。切换 GPU/CPU 后端通常无效：请重新安装对应变体，"
        "或改装官方 CPU 变体后重试。",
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
    code_hex = ""
    if code is not None:
        # Windows 原生崩溃码常以 NTSTATUS 十进制返回（如 3221225501 == 0xC000001D），
        # 同时给 hex 才能命中按异常码书写的归因规则与检索习惯。
        code_hex = f"0x{int(code) & 0xFFFFFFFF:08x}"
        head += f"，退出码 {code}（{code_hex.upper()}）"
    lines = [head]
    hint_source = f"{tail}\n退出码 {code_hex}" if code_hex else tail
    hint = diagnose_log_tail(hint_source)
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

#: 启动配置/参数校验错误：进程在健康检查前退出，但与设备、模型权重都无关，
#: 换 GPU、换设备名、熔断降级 CPU 或重试都不会改变结果（如空 models 数组）。
_CONFIG_NEEDLES: tuple[str, ...] = (
    "non-empty models array",
    "models array",
    "ui_management",
    "config requires",
    "invalid server config",
)

#: 运行时二进制/依赖与本机不兼容：非法指令、缺导出入口等。降级到同一安装包的 CPU
#: 配置未必可解（可能是变体构建或 DLL 错配），需要重装或换 CPU 变体，不写 GPU 熔断。
_RUNTIME_INCOMPAT_NEEDLES: tuple[str, ...] = (
    "0xc000001d",
    "illegal instruction",
    "status_illegal_instruction",
    "0xc0000139",
    "entry point not found",
    "procedure not found",
)

#: GPU 后端熔断：账本落盘（见 ``infra.gpu_fuse``），重启后不再撞已证不可用的后端；
#: 换变体重装后因变体对不上自动失效，同变体重装由安装完成路径显式清账。
def _installed_variant(data_dir: Path) -> str:
    if not audio_assets.installed(data_dir):
        return ""
    return str(audio_assets.marker_state(data_dir).get("variant") or "")


def mark_gpu_incompatible(data_dir: Path, backend: str, reason: str) -> None:
    """记录某数据目录下的 GPU 后端不可用，后续 auto 解析直接落 CPU。"""
    gpu_fuse.record(data_dir, backend, reason, variant=_installed_variant(data_dir))


def gpu_disabled_reason(data_dir: Path, backend: str) -> str:
    reason_text = gpu_fuse.reason(
        data_dir, backend, variant=_installed_variant(data_dir)
    )
    if reason_text and not is_gpu_backend_failure(reason_text):
        # 旧版本可能把空模型配置、模型损坏或指令集不兼容误记成 GPU 熔断。读账时按当前
        # 分类器识别并清掉这条脏账，避免一次确定性错误把 auto 永久压到同样会失败的 CPU。
        gpu_fuse.clear(data_dir, backend)
        return ""
    return reason_text


def reset_gpu_compatibility(data_dir: Path | None = None) -> None:
    """清除 GPU 熔断记录（测试隔离 / 显式重试 GPU 时使用）。"""
    gpu_fuse.clear(data_dir)


def classify_failure(error: BaseException | str) -> str:
    """把一次启动/请求失败归入有限类别，决定熔断、换设备重试与用户提示。

    - ``config``：启动配置或请求参数校验（空 models、ui_management、bad request）；
    - ``runtime``：二进制指令集/动态库不兼容（0xC000001D、缺入口），需重装/换变体；
    - ``asset``：模型/音素/鉴权等换后端同样复现的资产或业务错误；
    - ``device``：明确的 GPU 原生不兼容（CUDA 内核、OOM、设备丢失）；
    - ``process``：连接重置/进程退出等弱崩溃信号，且未被上面的确定性类别排除；
    - ``unknown``：无法归类。

    确定性类别优先于 GPU 词与崩溃弱信号：启动日志尾部常带正常的 Vulkan 设备枚举行，
    不能因为同一段文本里出现 ``ggml_vulkan`` 就把配置错误判成显卡故障。
    """
    text = str(error).lower()
    if any(needle in text for needle in _CONFIG_NEEDLES):
        return "config"
    if any(needle in text for needle in _RUNTIME_INCOMPAT_NEEDLES):
        return "runtime"
    if any(needle in text for needle in _NON_DEVICE_NEEDLES):
        return "asset"
    if any(needle in text for needle in _GPU_NATIVE_NEEDLES):
        return "device"
    if any(needle in text for needle in _PROCESS_CRASH_NEEDLES):
        return "process"
    return "unknown"


def is_gpu_backend_failure(error: BaseException | str) -> bool:
    """错误是否属于可换 CPU 兜底的 GPU/进程崩溃类。

    仅 ``device`` 与未被确定性原因排除的 ``process`` 成立；配置校验、运行时指令集
    不兼容、模型/音素/请求参数等换 CPU 同样会复现的错误不熔断、不静默降级。
    """
    return classify_failure(error) in ("device", "process")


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
            threads if threads is not None else compute_budget.llama_threads()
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
                failure_kind = classify_failure(str(exc))
                # 配置/资产/指令集错误与选用哪块 GPU 无关：换设备名再启动只会复现，
                # 直接上抛（_note_gpu_failure 对这些类别不会写熔断）。
                deterministic = failure_kind in ("config", "asset", "runtime")
                if index == len(attempts) - 1 or not exited or deterministic:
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
            if self._log_path is not None:
                message += f"\n完整日志：{self._log_path}"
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
