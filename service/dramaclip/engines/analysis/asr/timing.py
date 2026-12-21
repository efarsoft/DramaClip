"""转写分块的时间口径：切点落在采样网格上，时间戳按实际采样起点回填。

分块边界用浮点秒算完再 `int(秒 × 采样率)` 截断，切片起点与回填偏移就会差最多一个
采样；多块拼起来是逐块累积的系统偏差。这里统一按 round(秒 × 采样率) 取整样本，
切片返回**实际**起点（首样本号 / 采样率），调用方一律用这个值折回整条音频。
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.models import AsrSegment


@dataclass(frozen=True)
class WavSlice:
    """一段切出来的 wav 音频，以及它在整条音频里的实际采样起点。"""

    audio: bytes
    offset_s: float
    duration_s: float

    @property
    def end_s(self) -> float:
        return self.offset_s + self.duration_s


def wav_info(wav_path: Path) -> tuple[int, float]:
    """(采样率, 时长秒)；读不出来按 16k、0 秒算。"""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = int(wf.getframerate())
            frames = int(wf.getnframes())
            return (rate if rate > 0 else 16000, frames / rate if rate > 0 else 0.0)
    except (OSError, wave.Error, EOFError):
        return 16000, 0.0


def sample_index(seconds: float, rate: int) -> int:
    """秒 → 最近的采样本号（下限 0）。"""
    return max(0, round(seconds * rate)) if rate > 0 else 0


def wav_slice(wav_path: Path, start: float, end: float) -> WavSlice:
    """从整条音频切出 [start, end) 秒，封成一条完整 wav；采样率、位宽、声道照原样。

    start / end 先各自取整到样本再切，返回的是实际切到的采样区间（不是请求值）——
    块内时间加 offset_s 才是整条音频上的真实时刻。
    """
    with wave.open(str(wav_path), "rb") as source:
        rate = int(source.getframerate())
        if rate <= 0:
            return WavSlice(b"", 0.0, 0.0)
        total = int(source.getnframes())
        first = min(total, sample_index(start, rate))
        last = min(total, max(first, sample_index(end, rate)))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as piece:
            piece.setparams(source.getparams())
            source.setpos(first)
            piece.writeframes(source.readframes(last - first))
        return WavSlice(buffer.getvalue(), first / rate, (last - first) / rate)


def speech_chunks(
    wav_path: Path, duration: float, max_seconds: float
) -> list[tuple[float, float]]:
    """按能量停顿把音频切成不超过 max_seconds 的块（绝对秒），切点落在停顿中点。

    块边界量化到采样网格且首尾相接（后块起点 = 前块重点）；起点从 0 秒、终点包到
    末段语音后 1 秒：能量检测会把轻声片头判成静音，块边界不能把没判成语音的片头
    片尾切出去。
    """
    rate, _ = wav_info(wav_path)
    try:
        clips = pause_split.speech_clips(
            wav_path, max_clip_s=max(max_seconds / 2.0, 5.0)
        )
    except Exception as exc:  # noqa: BLE001 - 停顿分析不可用时退整条硬分
        _LOGGER.warning(
            "停顿切分不可用（%s），整条按 %.0f 秒硬分：%s",
            type(exc).__name__,
            max_seconds,
            exc,
        )
        clips = []
    regions = [
        (max(0.0, float(clip.start)), min(duration, float(clip.end)))
        for clip in clips
        if clip.end > clip.start
    ]
    regions = [(a, b) for a, b in regions if b > a]
    cuts: list[int] = [0]
    min_gap = max(1, sample_index(0.05, rate))
    for prev, cur in pairwise(regions):
        middle = sample_index((prev[1] + cur[0]) / 2.0, rate)
        if middle > cuts[-1] + min_gap:
            cuts.append(middle)
    tail = sample_index(
        min(duration, regions[-1][1] + 1.0) if regions else duration, rate
    )
    if tail > cuts[-1] + min_gap:
        cuts.append(tail)
    cap = max(1, sample_index(max_seconds, rate))
    chunks: list[tuple[int, int]] = []
    first_index = 0
    while first_index < len(cuts) - 1:
        last_index = first_index + 1
        while last_index + 1 < len(cuts) and cuts[last_index + 1] - cuts[first_index] <= cap:
            last_index += 1
        start, end = cuts[first_index], cuts[last_index]
        if end - start > cap:
            # 单个区间就超长（前面有很长的静音，或检测不到停顿）：按上限硬分
            pos = start
            while end - pos > cap:
                chunks.append((pos, pos + cap))
                pos += cap
            if end > pos:
                chunks.append((pos, end))
        else:
            chunks.append((start, end))
        first_index = last_index
    return [(a / rate, b / rate) for a, b in chunks if b > a]


def chunk_edge_gap(segments: list[AsrSegment], start: float, end: float) -> float:
    """一块对齐后的末字/首字离块边的最大距离（秒）：对齐器在块内整体缩水或偏移的信号。

    对齐结果只在块内相对；如果最后一个字比块尾早很多，要么收尾有长静音，
    要么整块时间被压窄成一段假时间。只进日志不做门槛（正常块也可能带静音尾巴）。
    """
    first = next((item.start for item in segments if item.words), None)
    last = next((item.end for item in reversed(segments) if item.words), None)
    if first is None or last is None:
        return 0.0
    return max(max(0.0, first - start), max(0.0, end - last))


def linear_drift(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """(时间秒, 残差秒) 的最小二乘拟合：(截距秒, 斜率秒/分)；点数不足或自变量无方差返回 None。

    只用于观测对齐器是否在整集范围内线性偏（不改字戳，阈值等跨集数据定）。
    """
    if len(points) < 2:
        return None
    xs = [t / 60.0 for t, _r in points]
    ys = [r for _t, r in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x < 1e-12:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / var_x
    return mean_y - slope * mean_x, slope

