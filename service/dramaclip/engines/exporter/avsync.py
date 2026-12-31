"""avsync 采样子集：按成片/源对照挑采样点、抽 PCM 窗口、互相关求偏移。

原声段对源集音频；旁白段对对应 TTS 文件（原声被压底/删除，源对不上）。
偏移是成片相对参照音频的时间差，测量失败返回 None——测量是增强不是义务。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

# avsync 采样参数：五点位（8%/25%/50%/75%/92%）、窗口 2s（成片）/3s（源）、采样率 16k
_AVSYNC_FRACTIONS = (0.08, 0.25, 0.5, 0.75, 0.92)
_AVSYNC_SAMPLE_RATE = 16000
_AVSYNC_FILM_WIN_S = 2.0
_AVSYNC_SOURCE_WIN_S = 3.0
_AVSYNC_TOL_S = 0.04  # 中位偏移与离散度阈值（互相关实测口径）
# 参照窗以同一采样中心向两侧展开：3s 源窗比 2s 成片窗早开始 0.5s。互相关原始
# lag 量的是成片窗起点在源窗中的位置，判音画偏移前必须扣掉这个固定几何差。
_WINDOW_CENTER_OFFSET_S = (_AVSYNC_SOURCE_WIN_S - _AVSYNC_FILM_WIN_S) / 2


def avsync_sample_points(
    timeline: list[Any],
    duration_fractions: tuple[float, ...] = _AVSYNC_FRACTIONS,
    *,
    measured_spans: Sequence[Mapping[str, Any]] | None = None,
    film_duration_s: float | None = None,
) -> list[tuple[float, str, float]]:
    """按成片时间轴选 avsync 采样点（纯函数）：(成片时刻, 集 id, 源时刻)。

    只采 **原声段**：旁白段的声音是 TTS（原声被删/压底），互相关对不上源。
    源时刻 = 段源起点 +（成片时刻 − 段成片起点），时间轴顺序累加成片起点。

    measured_spans：渲染层实测段对照（encoder._segment_offsets 的记录：
    film_start/episode_id/audio/source_start）。给了就用实测刻度——声明窗口
    不含 jitter/保护区/atempo，多段累积漂移可吃掉整个互相关搜索窗（漂移
    <窗时算进 lag 假红、>窗时样本被丢归灰，两个方向都失真）。缺席（旧片
    重测/无对照边车）回退声明窗口映射＝旧行为。
    """
    if measured_spans:
        return _avsync_points_measured(measured_spans, duration_fractions, film_duration_s)
    points: list[tuple[float, str, float]] = []
    film_cursor = 0.0
    spans: list[tuple[float, float, str, float]] = []
    for segment in timeline:
        length = float(segment.end) - float(segment.start)
        spans.append(
            (film_cursor, film_cursor + length, str(segment.episode_id), float(segment.start))
        )
        film_cursor += length
    for fraction in duration_fractions:
        film_t = film_cursor * fraction
        span = next((s for s in spans if s[0] <= film_t <= s[1]), None)
        if span is None:
            continue
        film_start, film_end, episode_id, source_start = span
        segment = next(
            (
                seg
                for seg in timeline
                if str(seg.episode_id) == episode_id and seg.audio == "original"
                and film_start <= film_t <= film_end
            ),
            None,
        )
        if segment is None:
            continue  # 采样点落在旁白段：跳过（TTS 音轨对不上源）
        source_t = source_start + (film_t - film_start)
        points.append((film_t, episode_id, round(source_t, 3)))
    return points


def _avsync_points_measured(
    measured: Sequence[Mapping[str, Any]],
    duration_fractions: tuple[float, ...],
    film_duration_s: float | None,
) -> list[tuple[float, str, float]]:
    """实测刻度版采样：段长=相邻实测起点的差（尾段用成片实测总长补齐）。

    源锚=渲染层记录的 jitter 后安全窗起点（source_start），不是声明 start——
    两个值差着 ±0.3s/段的保护区外扩，累积起来正是互相关假红/丢样的来源。
    """
    ordered = sorted(measured, key=lambda rec: float(rec.get("film_start") or 0.0))
    if not ordered:
        return []
    total = (
        film_duration_s
        if film_duration_s is not None and film_duration_s > 0
        else float(ordered[-1].get("film_start") or 0.0)
    )
    spans: list[tuple[float, float, str, float, str]] = []
    for pos, rec in enumerate(ordered):
        start = float(rec.get("film_start") or 0.0)
        end = (
            float(ordered[pos + 1].get("film_start") or 0.0)
            if pos + 1 < len(ordered)
            else max(total, start)
        )
        spans.append(
            (
                start,
                end,
                str(rec.get("episode_id") or ""),
                float(rec.get("source_start") or 0.0),
                str(rec.get("audio") or ""),
            )
        )
    points: list[tuple[float, str, float]] = []
    for fraction in duration_fractions:
        film_t = total * fraction
        span = next((item for item in spans if item[0] <= film_t <= item[1]), None)
        if span is None or span[4] != "original":
            continue  # 采样点落在旁白段：跳过（TTS 音轨对不上源）
        film_start, _film_end, episode_id, source_start, _audio = span
        points.append((film_t, episode_id, round(source_start + (film_t - film_start), 3)))
    return points


def _narration_spans(
    timeline: list[Any],
    measured_spans: Sequence[Mapping[str, Any]] | None,
    film_duration_s: float | None,
    narration_audio: Mapping[int, str],
) -> tuple[list[tuple[float, float, str, str]], float]:
    """(成片起, 成片止, 音频角色, TTS 路径) 列表与成片总长；实测刻度优先。"""
    if measured_spans:
        ordered = sorted(measured_spans, key=lambda rec: float(rec.get("film_start") or 0.0))
        if not ordered:
            return [], 0.0
        total = (
            film_duration_s
            if film_duration_s is not None and film_duration_s > 0
            else float(ordered[-1].get("film_start") or 0.0)
        )
        spans: list[tuple[float, float, str, str]] = []
        for pos, rec in enumerate(ordered):
            path = narration_audio.get(int(rec.get("seq") or 0))
            if path is None:
                continue
            start = float(rec.get("film_start") or 0.0)
            end = (
                float(ordered[pos + 1].get("film_start") or 0.0)
                if pos + 1 < len(ordered)
                else max(total, start)
            )
            spans.append((start, end, str(rec.get("audio") or ""), path))
        return spans, total
    cursor = 0.0
    spans_declared: list[tuple[float, float, str, str]] = []
    for index, segment in enumerate(timeline):
        length = float(segment.end) - float(segment.start)
        path = narration_audio.get(index)
        if path is not None:
            spans_declared.append((cursor, cursor + length, str(segment.audio), path))
        cursor += length
    return spans_declared, cursor


def narration_sample_points(
    timeline: list[Any],
    duration_fractions: tuple[float, ...] = _AVSYNC_FRACTIONS,
    *,
    measured_spans: Sequence[Mapping[str, Any]] | None = None,
    film_duration_s: float | None = None,
    narration_audio: Mapping[int, str] | None = None,
) -> list[tuple[float, str, float]]:
    """旁白段的 avsync 采样点：(成片时刻, TTS 文件路径, TTS 文件内时刻)。

    只取旁白/压底段且 TTS 文件在盘上；成片时刻按实测段刻度（给了 measured_spans）
    或声明时间轴累加。TTS 在段内从 0 起播（旁白不做变速，微扰的 ±0.4% 在互相关
    窗口内可忽略）。
    """
    if not narration_audio:
        return []
    spans, total = _narration_spans(timeline, measured_spans, film_duration_s, narration_audio)
    if not spans or total <= 0:
        return []
    points: list[tuple[float, str, float]] = []
    for fraction in duration_fractions:
        film_t = total * fraction
        span = next((item for item in spans if item[0] <= film_t <= item[1]), None)
        if span is None or span[2] not in ("narration", "ducked"):
            continue
        points.append((film_t, span[3], round(film_t - span[0], 3)))
    return points


def measure_narration_offsets(
    video: Any, samples: list[tuple[float, str, float]]
) -> list[tuple[float, float]] | None:
    """旁白采样点逐点抽成片窗与 TTS 文件窗互相关，返回 [(成片时刻, 偏移ms)]；不足两点 None。"""
    offsets: list[tuple[float, float]] = []
    for film_t, tts_path, tts_t in samples:
        if not Path(tts_path).is_file():
            continue
        film_win = _extract_pcm_window(video, film_t - _AVSYNC_FILM_WIN_S / 2, _AVSYNC_FILM_WIN_S)
        source_win = _extract_pcm_window(
            Path(tts_path), tts_t - _AVSYNC_SOURCE_WIN_S / 2, _AVSYNC_SOURCE_WIN_S
        )
        if film_win is None or source_win is None:
            continue
        lag_ms = _aligned_lag_ms(film_win, source_win)
        if lag_ms is None:
            continue
        offsets.append((round(film_t, 3), lag_ms))
    return offsets if len(offsets) >= 2 else None


def _extract_pcm_window(path: Any, start_s: float, duration_s: float) -> Any | None:
    """ffmpeg 抽单声道 16k s16le PCM 窗口；失败返回 None（测量是增强不是义务）。"""
    import subprocess  # noqa: PLC0415

    from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg  # noqa: PLC0415

    try:
        result = subprocess.run(  # noqa: S603
            [
                resolve_ffmpeg(),
                "-v", "error",
                "-ss", f"{max(0.0, start_s):.3f}",
                "-t", f"{duration_s:.3f}",
                "-i", str(path),
                "-ac", "1",
                "-ar", str(_AVSYNC_SAMPLE_RATE),
                "-f", "s16le",
                "-",
            ],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout:
        return None
    import numpy as np  # noqa: PLC0415 - ml extras 懒加载

    return np.frombuffer(result.stdout, dtype=np.int16).astype(np.float64)


def _correlation_lag_s(film: Any, source: Any) -> float | None:
    """FFT 互相关求 film 窗在 source 窗中的偏移（秒，正=film 滞后）。窗口无相关峰
    （能量过低）返回 None。"""
    import numpy as np  # noqa: PLC0415

    film_n = film - film.mean()
    source_n = source - source.mean()
    film_norm = np.sqrt(np.sum(film_n**2))
    source_norm = np.sqrt(np.sum(source_n**2))
    if film_norm < 1e-9 or source_norm < 1e-9:
        return None
    size = 1
    while size < len(source_n) + len(film_n) - 1:
        size *= 2
    corr = np.fft.irfft(
        np.fft.rfft(film_n, size) * np.conjugate(np.fft.rfft(source_n, size)), size
    )
    peak = int(np.argmax(corr))
    if peak > size // 2:
        peak -= size  # 负滞后回卷
    # 该相关序号是「film 相对 source 的提前量」的相反数：取负得滞后偏移（秒）
    return -peak / _AVSYNC_SAMPLE_RATE


def _aligned_lag_ms(film: Any, source: Any) -> float | None:
    """互相关 lag 扣除非等长采样窗的中心起点差，返回相对采样中心的毫秒偏移。"""
    lag_s = _correlation_lag_s(film, source)
    if lag_s is None:
        return None
    return round((lag_s - _WINDOW_CENTER_OFFSET_S) * 1000, 1)
