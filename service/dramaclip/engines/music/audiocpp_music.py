"""audio.cpp ACE-Step 配乐引擎：单文件 GGUF，走共享宿主 tasks 接口。"""

from __future__ import annotations

import base64
import binascii
import threading
import time
from pathlib import Path
from typing import Any

from dramaclip.engines.music.generator import INSTRUMENTAL_LYRICS, GenerateRequest
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra import compute
from dramaclip.infra.model_manager import audio_assets

FAMILY = "ace_step"
_MODEL_REL = Path("ACE-Step1.5-GGUF") / "turbo" / "ace-step-1.5-turbo-bf16.gguf"
MODEL_SIZE = 10_090_406_336
MODEL_SHA256 = "7aa8cc911bb7e47647bba619cf25afc22a42e35c568a102cd9a3b28a54b94013"
_MODEL_SOURCES = (
    "https://modelscope.cn/models/audio-cpp/audio.cpp-gguf/resolve/master/"
    "ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf",
    "https://hf-mirror.com/audio-cpp/audio.cpp-gguf/resolve/main/"
    "ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf",
    "https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/main/"
    "ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf",
)
_GENERATION_TIMEOUT_S = 3600.0
_COMPONENT = "music.acestep"

# 配乐默认线程安全：共享宿主内部已串行化请求，这里只保护统计字段。
_LOCK = threading.Lock()


def model_path(models_dir: Path) -> Path:
    return models_dir / "music" / "audiocpp" / FAMILY / _MODEL_REL


def installed_model(models_dir: Path) -> Path | None:
    path = model_path(models_dir)
    try:
        return path if path.is_file() and path.stat().st_size == MODEL_SIZE else None
    except OSError:
        return None


def available(models_dir: Path) -> bool:
    return audio_assets.installed(models_dir.parent) and installed_model(models_dir) is not None


def _payload(request: GenerateRequest) -> dict[str, Any]:
    lyrics = "" if request.lyrics == INSTRUMENTAL_LYRICS else request.lyrics
    payload: dict[str, Any] = {
        "text": request.caption,
        "lyrics": lyrics,
        "duration_sec": float(request.duration_s),
    }
    if request.bpm is not None:
        payload["bpm"] = int(round(request.bpm))
    if request.seed is not None:
        payload["seed"] = int(request.seed)
    return payload


def _extract_wav(result: dict[str, Any]) -> bytes:
    encoded: Any = result.get("audio")
    named = result.get("named_audio_outputs")
    if not isinstance(encoded, str) and isinstance(named, list):
        for entry in named:
            if isinstance(entry, dict) and isinstance(entry.get("audio"), str):
                encoded = entry["audio"]
                break
    if not isinstance(encoded, str) or not encoded:
        raise RuntimeError("配乐任务未返回音频")
    try:
        wav = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RuntimeError(f"配乐任务音频解码失败：{exc}") from exc
    if len(wav) <= 44 or wav[:4] != b"RIFF":
        raise RuntimeError("配乐任务返回的音频不是有效 WAV")
    return wav


class AudiocppMusicEngine:
    """audio.cpp ACE-Step 后端：接口对齐 AceStepEngine。"""

    is_cloud = False

    def __init__(
        self, models_dir: Path, device: str = "auto", *, data_dir: Path | None = None
    ) -> None:
        self._models_dir = models_dir
        self._data_dir = data_dir or models_dir.parent
        self._device = compute.normalize_requested(device)
        self._report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return "audiocpp"

    def is_available(self) -> tuple[bool, str]:
        if not audio_assets.installed(self._data_dir):
            return False, "audio.cpp 运行时未安装（引擎页下载语音运行时）"
        if installed_model(self._models_dir) is None:
            return False, "缺模型资产 ACE-Step 1.5 Turbo GGUF（先在引擎页下载）"
        try:
            audiocpp_runtime.backend_for(self._data_dir, self._device)
        except (RuntimeError, compute.ComputeUnavailableError) as exc:
            return False, str(exc)
        return True, "模型就绪"

    def compute(self) -> compute.ComputeReport | None:
        with _LOCK:
            return self._report

    def release_worker(self) -> None:
        return

    def synthesize(self, request: GenerateRequest, out_dir: Path) -> Path:
        available_now, reason = self.is_available()
        if not available_now:
            raise RuntimeError(reason)
        backend, note = audiocpp_runtime.backend_for(self._data_dir, self._device)
        host = audiocpp_runtime.acquire_host(
            self._data_dir, backend, requested=self._device, reason=note
        )
        try:
            result = host.request_task(
                FAMILY, _payload(request), timeout=_GENERATION_TIMEOUT_S
            )
        finally:
            host.release()
        wav = _extract_wav(result)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"acestep_{int(time.time() * 1000)}.wav"
        tmp = path.with_suffix(".part")
        tmp.write_bytes(wav)
        tmp.replace(path)
        with _LOCK:
            self._report = compute.ComputeReport(
                component=_COMPONENT,
                requested=self._device,
                resolved=backend,
                actual=backend,
                fallback=False,
                reason=note if backend == "cpu" else "",
                device=backend,
            )
        return path
