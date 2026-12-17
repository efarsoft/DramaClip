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
PRECISIONS: tuple[str, ...] = ("q8", "bf16")
DEFAULT_PRECISION = "q8"
_Q8_REL = Path("ACE-Step1.5-GGUF") / "turbo" / "ace-step-1.5-turbo-q8_0.gguf"
_BF16_REL = Path("ACE-Step1.5-GGUF") / "turbo" / "ace-step-1.5-turbo-bf16.gguf"
# 保留旧常量名给既有测试与 Q8 默认档；BF16 单独常量。
_MODEL_REL = _Q8_REL
MODEL_SIZE = 6_185_468_096
MODEL_SHA256 = "1f0015f81c10a1182531e6207c7aeaa060b8cad3470a2f88daa3cb74ed636e63"
BF16_MODEL_SIZE = 10_090_406_336
BF16_MODEL_SHA256 = "7aa8cc911bb7e47647bba619cf25afc22a42e35c568a102cd9a3b28a54b94013"
_PRECISION_LABELS = {"q8": "Q8", "bf16": "BF16"}
_GENERATION_TIMEOUT_S = 3600.0
_COMPONENT = "music.acestep"

# 配乐默认线程安全：共享宿主内部已串行化请求，这里只保护统计字段。
_LOCK = threading.Lock()


def normalize_precision(value: str | None) -> str:
    precision = str(value or DEFAULT_PRECISION).strip().lower()
    if precision not in PRECISIONS:
        raise ValueError(f"precision 只支持 {' / '.join(PRECISIONS)}，收到：{value!r}")
    return precision


def _variant_spec(precision: str) -> tuple[Path, int, str]:
    normalized = normalize_precision(precision)
    if normalized == "bf16":
        return _BF16_REL, BF16_MODEL_SIZE, BF16_MODEL_SHA256
    return _Q8_REL, MODEL_SIZE, MODEL_SHA256


def model_path(models_dir: Path, precision: str = DEFAULT_PRECISION) -> Path:
    relative, _size, _sha = _variant_spec(precision)
    family_dir = "ace_step_bf16" if normalize_precision(precision) == "bf16" else FAMILY
    return models_dir / "music" / "audiocpp" / family_dir / relative


def installed_model(
    models_dir: Path, precision: str = DEFAULT_PRECISION
) -> Path | None:
    path = model_path(models_dir, precision)
    _relative, expected_size, _sha = _variant_spec(precision)
    try:
        return path if path.is_file() and path.stat().st_size == expected_size else None
    except OSError:
        return None


def available(models_dir: Path, precision: str = DEFAULT_PRECISION) -> bool:
    return (
        audio_assets.installed(models_dir.parent)
        and installed_model(models_dir, precision) is not None
    )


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


def _is_backend_crash(exc: RuntimeError) -> bool:
    text = str(exc)
    return "10054" in text or "提前退出" in text or "连接被重置" in text


class AudiocppMusicEngine:
    """audio.cpp ACE-Step 后端：接口对齐 AceStepEngine。"""

    is_cloud = False

    def __init__(
        self,
        models_dir: Path,
        device: str = "auto",
        *,
        data_dir: Path | None = None,
        precision: str = DEFAULT_PRECISION,
    ) -> None:
        self._models_dir = models_dir
        self._data_dir = data_dir or models_dir.parent
        self._device = compute.normalize_requested(device)
        self._precision = normalize_precision(precision)
        self._report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return "audiocpp"

    def is_available(self) -> tuple[bool, str]:
        if not audio_assets.installed(self._data_dir):
            return False, "audio.cpp 运行时未安装（引擎页下载语音运行时）"
        if installed_model(self._models_dir, self._precision) is None:
            label = _PRECISION_LABELS[self._precision]
            return (
                False,
                f"缺模型资产 ACE-Step 1.5 Turbo {label} GGUF（先在引擎页下载）",
            )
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
        try:
            return self._synthesize_backend(request, out_dir, backend, note)
        except RuntimeError as exc:
            if backend == "cpu" or self._device != "auto" or not _is_backend_crash(exc):
                raise
            fallback_note = f"{backend} 生成失败，回退 audio.cpp CPU：{exc}"
            return self._synthesize_backend(
                request,
                out_dir,
                "cpu",
                fallback_note,
                fallback=True,
                resolved=backend,
            )

    def _synthesize_backend(
        self,
        request: GenerateRequest,
        out_dir: Path,
        backend: str,
        note: str,
        *,
        fallback: bool = False,
        resolved: str | None = None,
    ) -> Path:
        host = audiocpp_runtime.acquire_host(
            self._data_dir,
            backend,
            requested=self._device,
            reason=note,
            music_model=model_path(self._models_dir, self._precision),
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
                resolved=resolved or backend,
                actual=backend,
                fallback=fallback,
                reason=note if backend == "cpu" else "",
                device=backend,
            )
        return path
