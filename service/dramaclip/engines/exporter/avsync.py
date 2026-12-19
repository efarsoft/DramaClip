"""avsync 采样子集：按成片/源对照挑采样点、抽 PCM 窗口、互相关求偏移。

采样只取原声段（旁白段的音轨是 TTS，对不上源）；偏移是成片相对源的时间差，
测量失败返回 None——测量是增强不是义务。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# avsync 采样参数：五点位（8%/25%/50%/75%/92%）、窗口 2s（成片）/3s（源）、采样率 16k
_AVSYNC_FRACTIONS = (0.08, 0.25, 0.5, 0.75, 0.92)
_AVSYNC_SAMPLE_RATE = 16000
_AVSYNC_FILM_WIN_S = 2.0
_AVSYNC_SOURCE_WIN_S = 3.0
_AVSYNC_TOL_S = 0.04  # 中位偏移与离散度阈值（互相关实测口径）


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
