"""audio.cpp 人声分离适配：44.1kHz 立体声过 ffmpeg 后调 /v1/tasks/run 取 vocals 轨。"""

from __future__ import annotations

import base64
import logging
import os
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.engines.tts.reference_clean import cleaned_path
from dramaclip.infra import compute
from dramaclip.infra.compute import ComputeReport
from dramaclip.infra.ffmpeg import binaries
from dramaclip.infra.model_manager import audio_assets
from dramaclip.infra.model_manager.fetch import DownloadCancelled, download_file

_LOGGER = logging.getLogger(__name__)

FAMILY = "htdemucs"
_RELATIVE_MODEL_PATH = Path("HTDemucs-GGUF") / "htdemucs-f16.gguf"
_MODEL_SIZE = 84_059_168
_MODEL_SHA256 = "f8c54ba35df95aafea7881eac214b58ec18a73cbcb6ff5a90f4b762631a286b6"
_MODEL_SOURCES = (
    "https://modelscope.cn/models/audio-cpp/audio.cpp-gguf/resolve/master/"
    "HTDemucs-GGUF/htdemucs-f16.gguf",
    "https://hf-mirror.com/audio-cpp/audio.cpp-gguf/resolve/main/"
    "HTDemucs-GGUF/htdemucs-f16.gguf",
    "https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/main/"
    "HTDemucs-GGUF/htdemucs-f16.gguf",
)
_TASK_TIMEOUT_S = 900.0
_CONVERT_TIMEOUT_S = 300.0


@dataclass(frozen=True)
class SeparationResult:
    path: Path
    compute: ComputeReport


def model_path(models_dir: Path) -> Path:
    return models_dir / "sep" / "audiocpp" / FAMILY / _RELATIVE_MODEL_PATH


def available(models_dir: Path) -> bool:
    return audio_assets.installed(models_dir.parent)


def ensure_model(models_dir: Path) -> Path:
    target = model_path(models_dir)
    if target.is_file() and target.stat().st_size == _MODEL_SIZE:
        return target
    if target.is_file():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for url in _MODEL_SOURCES:
        try:
            download_file(
                url,
                target,
                _MODEL_SIZE,
                expected_sha256=_MODEL_SHA256,
                cancel=threading.Event(),
            )
            return target
        except DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - 多源容错
            last = exc
            _LOGGER.warning("HTDemucs 模型下载源失败 %s：%s", url, exc)
    raise RuntimeError(f"HTDemucs 模型下载失败: {last}") from last


def clean_reference(
    models_dir: Path, src: Path, *, device: str = "auto"
) -> SeparationResult:
    data_dir = models_dir.parent
    requested = compute.normalize_requested(device)
    backend, reason = audiocpp_runtime.backend_for(data_dir, requested)
    ensure_model(models_dir)
    out = cleaned_path(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audiocpp-sep-", dir=str(out.parent)) as tmp:
        work_input = Path(tmp) / "input-44k-stereo.wav"
        _convert_input(src, work_input)
        host = audiocpp_runtime.acquire_host(
            data_dir, backend, requested=requested, reason=reason
        )
        try:
            result = host.request_task(
                FAMILY, {"audio": str(work_input.resolve())}, timeout=_TASK_TIMEOUT_S
            )
        finally:
            host.release()
    _write_vocals(result, out)
    report = ComputeReport(
        component="tts.separation",
        requested=requested,
        resolved=backend,
        actual=backend,
        fallback=False,
        reason=reason,
        device=backend,
    )
    compute.assert_success(report)
    return SeparationResult(path=out, compute=report)


def _convert_input(src: Path, dest: Path) -> None:
    cmd = [
        binaries.resolve_ffmpeg(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-c:a",
        "pcm_s16le",
        str(dest),
    ]
    result = subprocess.run(  # noqa: S603 - 固定二进制受控参数
        cmd, capture_output=True, timeout=_CONVERT_TIMEOUT_S, check=False
    )
    if result.returncode != 0 or not dest.is_file():
        detail = result.stderr.decode("utf-8", errors="replace")[-200:]
        raise RuntimeError(f"转换分离输入失败：{detail}")


def _write_vocals(result: dict[str, Any], out: Path) -> None:
    outputs = result.get("named_audio_outputs")
    chosen: dict[str, Any] | None = None
    if isinstance(outputs, list):
        for item in outputs:
            if isinstance(item, dict) and str(item.get("id") or "").lower() in {
                "vocals",
                "vocal",
            }:
                chosen = item
                break
    encoded = chosen.get("audio") if chosen is not None else result.get("audio")
    if not isinstance(encoded, str) or not encoded:
        names = [
            item.get("id")
            for item in outputs or []
            if isinstance(item, dict) and item.get("id")
        ]
        raise RuntimeError(f"audio.cpp 分离结果缺少 vocals 轨（返回：{names or '空'}）")
    try:
        raw = base64.b64decode(encoded)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("audio.cpp 分离返回音频不是合法 base64") from exc
    if len(raw) <= 44 or raw[:4] != b"RIFF":
        raise RuntimeError("audio.cpp 分离返回音频不是有效 WAV")
    temp = out.with_name(out.name + ".tmp")
    try:
        temp.write_bytes(raw)
        os.replace(temp, out)
    finally:
        temp.unlink(missing_ok=True)
