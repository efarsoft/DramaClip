"""audio.cpp MOSS 转写+说话人分离引擎（GGUF，单文件）。"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.infra import compute
from dramaclip.infra.model_manager import audio_assets

FAMILY = "moss_transcribe_diarize"
_MODEL_REL = Path("MOSS-Transcribe-Diarize-GGUF") / "moss-transcribe-diarize-bf16.gguf"
MODEL_SIZE = 1_833_018_080
MODEL_SHA256 = "5bc627289e2586fc2d9269afda15a305e545a4ff3512c902889be71d58e56ad5"
_MODEL_SOURCES = (
    "https://modelscope.cn/models/audio-cpp/audio.cpp-gguf/resolve/master/"
    "MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf",
    "https://hf-mirror.com/audio-cpp/audio.cpp-gguf/resolve/main/"
    "MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf",
    "https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/main/"
    "MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf",
)
_COMPONENT = "asr.audiocpp"
_TRANSCRIBE_TIMEOUT_S = 1800.0


def model_path(models_dir: Path) -> Path:
    return models_dir / "asr" / "audiocpp" / FAMILY / _MODEL_REL


def installed_model(models_dir: Path) -> Path | None:
    path = model_path(models_dir)
    try:
        return path if path.is_file() and path.stat().st_size == MODEL_SIZE else None
    except OSError:
        return None


def available(models_dir: Path) -> bool:
    return audio_assets.installed(models_dir.parent) and installed_model(models_dir) is not None


def _wav_sample_rate(wav_path: Path) -> int:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = int(wf.getframerate())
            return rate if rate > 0 else 16000
    except (OSError, wave.Error, EOFError):
        return 16000


def _time_of(item: dict[str, Any], key: str, rate: int) -> float:
    sample_key = f"{key}_sample"
    if sample_key in item:
        try:
            return float(item[sample_key]) / float(rate)
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(item.get(key, 0.0))
    except (TypeError, ValueError):
        return 0.0


def _speaker_at(
    start: float, end: float, turns: list[tuple[float, float, str]]
) -> str | None:
    best: str | None = None
    best_overlap = 0.0
    for turn_start, turn_end, speaker in turns:
        overlap = min(end, turn_end) - max(start, turn_start)
        if overlap > best_overlap:
            best_overlap = overlap
            best = speaker
    return best


def parse_result(
    result: dict[str, Any], *, sample_rate: int = 16000, diarize: bool = True
) -> list[AsrSegment]:
    turns: list[tuple[float, float, str]] = []
    raw_turns = result.get("speaker_turns")
    if isinstance(raw_turns, list):
        for item in raw_turns:
            if not isinstance(item, dict):
                continue
            turn_speaker = str(item.get("speaker_id") or "").strip()
            if turn_speaker == "":
                continue
            turns.append(
                (
                    _time_of(item, "start", sample_rate),
                    _time_of(item, "end", sample_rate),
                    turn_speaker,
                )
            )
    raw_segments = result.get("segments")
    source_items: list[dict[str, Any]] = (
        [item for item in raw_segments if isinstance(item, dict)]
        if isinstance(raw_segments, list) and raw_segments
        else [item for item in raw_turns if isinstance(item, dict)]
        if isinstance(raw_turns, list)
        else []
    )
    segments: list[AsrSegment] = []
    for item in source_items:
        text = str(item.get("text") or "").strip()
        if text == "":
            continue
        start = _time_of(item, "start", sample_rate)
        end = _time_of(item, "end", sample_rate)
        if end < start:
            end = start
        speaker: str | None = (
            str(item.get("speaker_id") or "").strip() or _speaker_at(start, end, turns)
            if diarize
            else None
        )
        segments.append(
            AsrSegment(
                start=round(start, 3),
                end=round(end, 3),
                text=text,
                speaker=speaker or None,
            )
        )
    return segments


class AudiocppAsrEngine:
    """MOSS-Transcribe-Diarize：转写、说话人分离与时间戳一次产出。"""

    supports_diarization = True
    supports_hotwords = False

    def __init__(
        self,
        models_dir: Path,
        data_dir: Path | None = None,
        *,
        device: str = "auto",
        diarize: bool = True,
    ) -> None:
        self._models_dir = models_dir
        self._data_dir = data_dir or models_dir.parent
        self._device = compute.normalize_requested(device)
        self._diarize = diarize
        self._report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return "audiocpp"

    def compute(self) -> compute.ComputeReport | None:
        return self._report

    def close(self) -> None:
        return

    def _ensure_ready(self) -> tuple[str, str]:
        if not audio_assets.installed(self._data_dir):
            raise RuntimeError("audio.cpp 运行时未安装：先到引擎中心下载语音运行时")
        if installed_model(self._models_dir) is None:
            raise RuntimeError(
                "缺 MOSS 转写模型（MOSS-Transcribe-Diarize GGUF）：先在引擎中心下载"
            )
        return audiocpp_runtime.backend_for(self._data_dir, self._device)

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if hotwords.strip():
            raise ValueError(
                "MOSS 转写不支持热词：请切换到 Paraformer 或 faster-whisper，或关闭热词后重试"
            )
        backend, note = self._ensure_ready()
        host = audiocpp_runtime.acquire_host(
            self._data_dir, backend, requested=self._device, reason=note
        )
        request: dict[str, Any] = {"audio": str(wav_path.resolve())}
        if language.strip() and language.strip() != "auto":
            request["language"] = language.strip()
        try:
            result = host.request_task(
                FAMILY, request, timeout=_TRANSCRIBE_TIMEOUT_S
            )
        finally:
            host.release()
        if not isinstance(result, dict):
            raise RuntimeError("MOSS 转写返回格式异常")
        segments = parse_result(
            result, sample_rate=_wav_sample_rate(wav_path), diarize=self._diarize
        )
        self._report = compute.ComputeReport(
            component=_COMPONENT,
            requested=self._device,
            resolved=backend,
            actual=backend,
            fallback=False,
            reason=note if backend == "cpu" else "",
            device=backend,
        )
        _LOGGER.info("audio.cpp MOSS 转写：%d 段", len(segments))
        return segments
