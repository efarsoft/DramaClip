"""TTS 原生停顿标签：把 ``[pause: 2s]`` 变成精确静音，并同步词界时间。

标签不是给 TTS 引擎念的普通文本。统一工厂在出口包一层透明代理：无标签时
零开销委托；有标签时分段合成、插入静音、拼接音频，并把后续词界整体后移。
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import shutil
import tempfile
import wave
from pathlib import Path
from typing import Any

from dramaclip.engines.tts.base import EngineCaps, TtsEngine, audio_duration_s
from dramaclip.engines.tts.local_bridge import MP3_BITRATE_KBPS
from dramaclip.infra import compute
from dramaclip.infra.ffmpeg import runner

_LOG = logging.getLogger(__name__)
_PAUSE_RE = re.compile(r"\[pause:\s*(\d+(?:\.\d+)?)\s*(ms|s)?\]", re.IGNORECASE)
_PAUSE_MARKER_RE = re.compile(r"\[\s*pause\s*:", re.IGNORECASE)
_MAX_PAUSE_S = 30.0


def parse_pause_text(text: str) -> list[tuple[str, str | float]]:
    """解析文本与停顿段；非法标签在合成前报错，绝不把标签念出来。"""
    segments: list[tuple[str, str | float]] = []
    cursor = 0
    for match in _PAUSE_RE.finditer(text):
        if match.start() > cursor:
            segments.append(("text", text[cursor:match.start()]))
        value = float(match.group(1))
        seconds = value / 1000.0 if (match.group(2) or "s").lower() == "ms" else value
        if not 0 < seconds <= _MAX_PAUSE_S:
            raise ValueError(f"停顿标签时长必须在 0~{_MAX_PAUSE_S:g} 秒之间：{match.group(0)}")
        segments.append(("pause", seconds))
        cursor = match.end()
    if cursor < len(text):
        segments.append(("text", text[cursor:]))
    if any(kind == "text" and _PAUSE_MARKER_RE.search(str(value)) for kind, value in segments):
        raise ValueError(f"无效停顿标签：{text}")
    return segments


def strip_pause_tags(text: str) -> str:
    """字幕/展示文本去掉停顿标签；合成侧已保证标签合法。"""
    return _PAUSE_RE.sub("", text)


def _cues_path(path: Path) -> Path:
    return path.with_name(path.stem + ".cues.json")


def _read_cues(path: Path) -> list[dict[str, Any]]:
    try:
        rows = json.loads(_cues_path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _estimated_cues(text: str, duration_s: float) -> list[dict[str, Any]]:
    chars = [char for char in text if char.isalnum()]
    if not chars or duration_s <= 0:
        return []
    step = duration_s / len(chars)
    return [
        {
            "text": char,
            "start": round(index * step, 3),
            "end": round((index + 1) * step, 3),
        }
        for index, char in enumerate(chars)
    ]


def _cues_cover_text(cues: list[dict[str, Any]], text: str) -> bool:
    spoken = "".join(str(cue.get("text") or "") for cue in cues)
    return "".join(char for char in spoken if char.isalnum()) == "".join(
        char for char in text if char.isalnum()
    )


def _write_silence(path: Path, duration_s: float, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * int(round(duration_s * sample_rate)))


def _concat_audio(parts: list[Path], out_path: Path, sample_rate: int) -> None:
    args = ["-hide_banner", "-loglevel", "error", "-y"]
    for part in parts:
        args.extend(["-i", str(part)])
    filters = [
        f"[{index}:a]aresample={sample_rate},aformat=sample_fmts=fltp:channel_layouts=mono[a{index}]"
        for index in range(len(parts))
    ]
    filters.append(
        "".join(f"[a{index}]" for index in range(len(parts)))
        + f"concat=n={len(parts)}:v=0:a=1[out]"
    )
    args.extend(["-filter_complex", ";".join(filters), "-map", "[out]"])
    # `.mp3` 目标必须钉码率：libmp3lame 对 22.05k 单声道的默认是 32kbps，这条拼接
    # 是带 `[pause]` 的段唯一的落盘出口（2026-12-10 与 finalize_audio 同源同值）
    if out_path.suffix.lower() == ".wav":
        args.extend(["-c:a", "pcm_s16le"])
    else:
        args.extend(["-c:a", "libmp3lame", "-b:a", f"{MP3_BITRATE_KBPS}k", "-ac", "1"])
    args.append(str(out_path))
    runner.run(args, timeout_s=120.0)


def _forwarded(inner: TtsEngine, **candidates: Any) -> dict[str, Any]:
    """只把内层 `synthesize` 真收的关键字转发过去（其余丢弃，不制造 TypeError）。"""
    params = inspect.signature(inner.synthesize).parameters
    accepts_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    out: dict[str, Any] = {}
    for name, value in candidates.items():
        if value is None or value == "":
            continue
        if accepts_var_kw or name in params:
            out[name] = value
    return out


class PauseTagEngine:
    """透明 TTS 代理：仅在文本含 ``[pause: Ns]`` 时改变合成路径。"""

    def __init__(self, inner: TtsEngine) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def name(self) -> str:
        return self._inner.name

    def capabilities(self) -> EngineCaps:
        return self._inner.capabilities()

    def is_available(self) -> tuple[bool, str]:
        return self._inner.is_available()

    def compute(self) -> compute.ComputeReport | None:
        return self._inner.compute()

    def synthesize(
        self,
        text: str,
        voice: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> Path:
        """透传 emo / duration_factor 给内层引擎。

        这个代理站在工厂出口、挡在所有调用前面：它只认 `(text, voice, out_path)` 时，
        上层声明的「情绪念」与「按窗口定长」会在这里炸成 TypeError（对上层完全
        不可见），或者更坏——被 `_engine_synthesize` 当成「引擎不支持」直接吃掉，
        情绪静默失效。所以按内层签名转发：内层不收的参数就不传。
        """
        extra = _forwarded(self._inner, emo=emo, duration_factor=duration_factor)
        segments = parse_pause_text(text)
        if not any(kind == "pause" for kind, _value in segments):
            return self._inner.synthesize(text, voice, out_path, **extra)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        sample_rate = self._inner.capabilities().sample_rate or 24000
        work_dir = Path(tempfile.mkdtemp(prefix=f".{out_path.stem}.pauses.", dir=out_path.parent))
        parts: list[Path] = []
        merged_cues: list[dict[str, Any]] = []
        offset = 0.0
        try:
            for index, (kind, value) in enumerate(segments):
                if kind == "pause":
                    part = work_dir / f"part-{index:04d}.wav"
                    _write_silence(part, float(value), sample_rate)
                    parts.append(part)
                    offset += float(value)
                    continue
                part = work_dir / f"part-{index:04d}{out_path.suffix or '.wav'}"
                produced = Path(self._inner.synthesize(str(value), voice, part, **extra))
                duration = audio_duration_s(produced)
                cues = _read_cues(produced)
                if not _cues_cover_text(cues, str(value)):
                    cues = _estimated_cues(str(value), duration)
                for cue in cues:
                    merged_cues.append(
                        {
                            **cue,
                            "start": round(float(cue.get("start") or 0.0) + offset, 3),
                            "end": round(float(cue.get("end") or 0.0) + offset, 3),
                        }
                    )
                parts.append(produced)
                offset += duration
            _concat_audio(parts, out_path, sample_rate)
            _cues_path(out_path).write_text(
                json.dumps(merged_cues, ensure_ascii=False), encoding="utf-8"
            )
            return out_path
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
