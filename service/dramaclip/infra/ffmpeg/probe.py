"""ffprobe 元信息：时长/分辨率/帧率/音轨。"""

from __future__ import annotations

import json
import subprocess  # noqa: S404 - 参数为受控列表
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip.infra.ffmpeg.binaries import resolve_ffprobe


@dataclass(frozen=True)
class MediaInfo:
    duration_s: float
    width: int
    height: int
    fps: float
    has_audio: bool
    # 分轨时长：用于「音轨是否覆盖到片尾」。默认 None 是为了让只关心格式信息的
    # 调用方（测试桩、封面探测）不必构造这两列。
    audio_duration_s: float | None = None
    video_duration_s: float | None = None

    @property
    def audio_vs_video_s(self) -> float | None:
        """视频轨减音轨（秒）：正值 = 音轨比画面短，片尾没有声音。"""
        if self.audio_duration_s is None or self.video_duration_s is None:
            return None
        return round(self.video_duration_s - self.audio_duration_s, 3)


def probe(path: Path) -> MediaInfo:
    """探测媒体文件；无法解析时抛 ValueError。"""
    result = subprocess.run(  # noqa: S603
        [
            resolve_ffprobe(),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"ffprobe 失败({path.name})：{result.stderr.strip()[:200]}")
    payload = json.loads(result.stdout)
    return _parse(payload, path)


def _parse(payload: dict, path: Path) -> MediaInfo:  # type: ignore[type-arg]
    streams = payload.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    has_audio = audio is not None
    if video is None:
        raise ValueError(f"无视频轨：{path.name}")
    duration = _duration(payload, video)
    return MediaInfo(
        duration_s=duration,
        width=int(video.get("width", 0)),
        height=int(video.get("height", 0)),
        fps=_fps(video),
        has_audio=has_audio,
        audio_duration_s=_stream_duration(payload, audio),
        video_duration_s=_stream_duration(payload, video),
    )


def _stream_duration(
    payload: dict[str, Any], stream: dict[str, Any] | None
) -> float | None:
    """单条流的时长：优先流自己的 duration，退回 format.duration。

    fallback 是必需的：MKV 一类容器常常只写 format 级时长，流上没有 duration 字段，
    此时「两轨等长」是容器的默认语义（不是缺测），归 format 时长即可。
    """
    if stream is None:
        return None
    for source in (stream.get("duration"), payload.get("format", {}).get("duration")):
        if source is None:
            continue
        try:
            return float(source)
        except (TypeError, ValueError):
            continue
    return None


def _duration(payload: dict, video: dict) -> float:  # type: ignore[type-arg]
    candidates = (payload.get("format", {}).get("duration"), video.get("duration"))
    for source in candidates:
        if source is None:
            continue
        try:
            return float(source)
        except (TypeError, ValueError):
            continue
    raise ValueError("无法确定时长")


def _fps(video: dict) -> float:  # type: ignore[type-arg]
    raw = video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1"
    numerator, _, denominator = raw.partition("/")
    try:
        den = float(denominator) if denominator else 1.0
        value = float(numerator) / den if den else 0.0
    except ValueError:
        return 0.0
    return value
