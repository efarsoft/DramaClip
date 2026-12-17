"""audio.cpp 本地服务托管：按已装变体生成 server.json、选端口、拉起并等 /health。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dramaclip.infra import compute, gpu, process_guard
from dramaclip.infra.model_manager import audio_assets

#: TTS 目录名即 audio.cpp 家族名；每族一个子目录，放本链路要用的 GGUF
FAMILIES: tuple[str, ...] = ("index_tts2", "qwen3_tts", "kokoro_tts", "cosyvoice3")
#: 人声分离候选家族，目录同样按家族名组织
SEP_FAMILIES: tuple[str, ...] = (
    "htdemucs",
    "mel_band_roformer",
    "htdemucs_6stems",
    "bs_roformer",
    "mossformer2",
)
ASR_FAMILIES: tuple[str, ...] = (
    "moss_transcribe_diarize",
    "qwen3_asr",
    "fun_asr_nano",
    "sense_asr",
)
TASK_FAMILIES: dict[str, tuple[str, ...]] = {
    "tts": FAMILIES,
    "sep": SEP_FAMILIES,
    "music": ("ace_step", "stable_audio"),
    "asr": ASR_FAMILIES,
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


@dataclass(frozen=True)
class AudiocppModel:
    """注册进 audio.cpp 服务配置的一条模型项。"""

    id: str
    family: str
    path: Path
    task: str = "tts"
    mode: str = "offline"


def discover_models(
    model_dir: Path, *, families: Sequence[str] = FAMILIES
) -> dict[str, Path]:
    """扫模型目录：家族子目录里取排序第一的 GGUF，没有的家族不进表。"""
    found: dict[str, Path] = {}
    if not model_dir.is_dir():
        return found
    for family in families:
        folder = model_dir / family
        if not folder.is_dir():
            continue
        ggufs = sorted(p for p in folder.rglob("*.gguf") if p.is_file())
        if not ggufs:
            continue
        found[family] = ggufs[0]
        for token in _FAMILY_MODEL_TOKENS.get(family, ()):
            preferred = next((p for p in ggufs if token in p.name.lower()), None)
            if preferred is not None:
                found[family] = preferred
                break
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
    return entries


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
            raise RuntimeError("audiocpp_server 进程已退出，无法继续请求")
        attempts = [self._device_name, ""] if self._device_name else [""]
        for index, device_name in enumerate(attempts):
            self._device_name = device_name
            try:
                self._start()
                return
            except RuntimeError:
                proc, self._proc = self._proc, None
                exited = proc is not None and proc.poll() is not None
                if proc is not None and not exited:
                    process_guard.stop(proc, grace_s=_STOP_GRACE_S)
                self._cleanup_config()
                if index == len(attempts) - 1 or not exited:
                    raise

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
        try:
            self._proc = subprocess.Popen(  # noqa: S603
                [str(self._exe), "--config", str(config)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=str(self._exe.parent),
                text=True,
            )
        except OSError as exc:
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
                self._cleanup_config()
                raise RuntimeError(f"audiocpp_server 提前退出，码 {code}")
            try:
                with urllib.request.urlopen(f"{self.base_url}/health", timeout=3) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                time.sleep(0.3)
        self.close()
        raise RuntimeError(f"audiocpp_server {_HEALTH_TIMEOUT_S:.0f}s 内未就绪")

    def request_speech(self, payload: dict[str, Any], *, timeout: float = 600.0) -> bytes:
        self.ensure()
        request = urllib.request.Request(
            f"{self.base_url}/v1/audio/speech",
            data=json.dumps(payload).encode("utf-8"),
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
            raise RuntimeError(f"audio.cpp 语音请求失败：{exc}") from exc

    def request_task(
        self, model_id: str, request: dict[str, Any], *, timeout: float = 600.0
    ) -> dict[str, Any]:
        self.ensure()
        payload = {"model": model_id, "request": request}
        http_request = urllib.request.Request(
            f"{self.base_url}/v1/tasks/run",
            data=json.dumps(payload).encode("utf-8"),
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
            raise RuntimeError(f"audio.cpp 任务请求失败：{exc}") from exc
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
