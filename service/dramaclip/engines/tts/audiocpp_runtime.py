"""audio.cpp 本地服务托管：按已装变体生成 server.json、选端口、拉起并等 /health。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from dramaclip.infra import compute, process_guard
from dramaclip.infra.model_manager import audio_assets

#: 目录名即 audio.cpp 家族名；每族一个子目录，放本链路要用的 GGUF
FAMILIES: tuple[str, ...] = ("index_tts2", "qwen3_tts", "kokoro_tts", "cosyvoice3")
_HEALTH_TIMEOUT_S = 60.0
_STOP_GRACE_S = 10.0

_VARIANT_BACKENDS: dict[str, str] = {
    "cuda133": "cuda",
    "cuda124": "cuda",
    "vulkan": "vulkan",
    "cpu": "cpu",
}


def discover_models(model_dir: Path) -> dict[str, Path]:
    """扫模型目录：家族子目录里取排序第一的 GGUF，没有的家族不进表。"""
    found: dict[str, Path] = {}
    if not model_dir.is_dir():
        return found
    for family in FAMILIES:
        folder = model_dir / family
        if not folder.is_dir():
            continue
        ggufs = sorted(p for p in folder.rglob("*.gguf") if p.is_file())
        if ggufs:
            found[family] = ggufs[0]
    return found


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
            f"tts.audiocpp 不支持 {intent}（可用 auto / gpu / cpu）"
        )
    if intent == "cpu":
        return "cpu", "显式指定 CPU"
    if intent == "gpu" and backend == "cpu":
        raise compute.ComputeUnavailableError("tts.audiocpp 请求 gpu，但已装的是 audio.cpp CPU 档")
    return backend, f"已装 {variant} 档"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class AudiocppServer:
    """一只 audiocpp_server 子进程：首请求拉起、/health 就绪、close 收尸。"""

    def __init__(
        self,
        *,
        exe: Path,
        data_dir: Path,
        models: dict[str, Path],
        backend: str,
        threads: int | None = None,
    ) -> None:
        self._exe = exe
        self._data_dir = data_dir
        self._models = dict(models)
        self._backend = backend
        self._threads = (
            threads if threads is not None else min(8, max(2, (os.cpu_count() or 4) // 2))
        )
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
        for family, path in self._models.items():
            models.append({
                "id": family,
                "family": family,
                "path": str(path.resolve()),
                "task": "tts",
                "mode": "offline",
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
            payload["device"] = 0
        return payload

    def ensure(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if self._proc is not None:
            raise RuntimeError("audiocpp_server 进程已退出，无法继续合成")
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
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = str(json.loads(detail)["error"]["message"])
            except (ValueError, KeyError, TypeError):
                detail = detail[:400]
            raise RuntimeError(f"audio.cpp 合成失败（HTTP {exc.code}）：{detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"audio.cpp 语音请求失败：{exc}") from exc

    def _cleanup_config(self) -> None:
        config, self._config = self._config, None
        if config is not None:
            config.unlink(missing_ok=True)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        process_guard.stop(proc, grace_s=_STOP_GRACE_S)
        self._cleanup_config()
