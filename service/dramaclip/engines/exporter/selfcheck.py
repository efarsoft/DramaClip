"""成片自检四项（09-10 §4.5 / 接口改动点 #29）：时长达标 · 含配音 · 无静音段 · 无长冻结帧。

判据从 scripts/verify_modes.py 逐字搬来（阈值 -70dB / 2.0s / max(8%,3s) 同源，
spec §10 开放项 1 写明是初值、未做真人校准），但身份不同：那边是全链路真机回归
门禁，这边是**逐片体检成绩单**——结果只落库供徽章显示，绝不挡导出、不改状态。

诚实纪律：任何一项量不到就写 pass=null（徽章灰「—」，宁灰勿假绿）；量到了
不过线才写 false（红 ✕ 带实测数）；量到了过线才是 true（绿勾）。未验证的东西
不能发通行证，所以「没测」与「测过没问题」必须是两种视觉。

成本纪律：mean_volume（volumedetect）与最长冻结帧（freezedetect）合并进
**一遍解码**（同一条 -f null 命令挂两个滤镜），导出任务尾部只多付一次整片
解码；时长与含配音两项零解码成本（复用既有 probe 结果与方案行）。
"""

from __future__ import annotations

import re
import subprocess  # noqa: S404 - 参数为受控列表
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Self

from dramaclip.engines.analysis import subtitle_ocr
from dramaclip.engines.exporter import film_assembly, loudness
from dramaclip.engines.subtitle.safe_zone import check_safe_zone
from dramaclip.infra.clock import now_ms
from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg

# 与 verify_modes.py 同源的阈值初值（那边 L83-84）；时长容差不在此定义——
# 自检的「时长达标」就是渲染后时长审计的产品化，判据由 encoder.AUDIT_DURATION_* 发号。
MIN_MEAN_VOLUME_DB = -70.0
MAX_FREEZE_S = 2.0

# 开场 3 秒质检（W4）：narration 模式开场应有旁白开口——前窗静默黑洞（文案没
# 落位/渲染错）是明确缺陷，原声模式（raw_clip 等）开场自有节奏不判。「有可闻
# 声」阈值 -45dB 是初值未做真人校准（verify_modes 同款纪律），实测数据到位再调。
OPENING_WINDOW_S = 3.0
OPENING_MIN_MEAN_DB = -45.0

# freezedetect 参数与 verify_modes.max_freeze_s 逐字同判：噪声门 -60dB、
# 只报 >=1.0s 的静止段；「无长冻结帧」的线在 MAX_FREEZE_S。
_FREEZE_VF = "freezedetect=n=-60dB:d=1.0"
_MEAN_VOLUME_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
_FREEZE_DURATION_RE = re.compile(r"freeze_duration:\s*(\d+(?:\.\d+)?)")

# 含配音判定的模式表（verify_modes.EXPECT_NARRATION 原样）：none=本就无旁白的
# 模式，有音轨即算过；one/many 还要求方案时间轴里真有下限条数的旁白段——
# 光有音轨不够，那可能是纯原声顶替了解说。
EXPECT_NARRATION: dict[str, str] = {
    "raw_clip": "none",
    "intro_narration": "one",
    "cross_narration": "many",
    "ultra_short_hook": "many",
    "dialogue_narration": "many",
    "full_narration": "many",
    "dual_host_chat": "many",
    "inner_monologue": "many",
    # 长剧情每集一句导语，3 集就是 3 段：按 one 判会让「导语只出了一条」漏过自检
    "long_story": "many",
}
_NARRATION_FLOOR = {"one": 1, "many": 2}
# 台词保护区外扩的逐段合法余量：safe_times 避字外移 + 尾垫，单段 ≤0.45s
# （±0.3s 挪移 + 台词尾 +0.15s）。逐段累积对快切形态不可忽略。
_SEGMENT_PROTECT_SLACK_S = 0.45


class AudioVideoMeasurement(tuple[float | None, float | None]):
    """两项测量值 + 失败原因；保持二元组解包/相等兼容。"""

    reason: str | None

    @property
    def mean_volume_db(self) -> float | None:
        return self[0]

    @property
    def max_freeze_s(self) -> float | None:
        return self[1]

    def __new__(
        cls,
        mean_volume_db: float | None,
        max_freeze_s: float | None,
        reason: str | None = None,
    ) -> Self:
        instance = super().__new__(cls, (mean_volume_db, max_freeze_s))
        instance.reason = reason
        return instance


def measure_audio_video_result(
    video: Path, *, timeout_s: float = 900.0
) -> AudioVideoMeasurement:
    """一遍解码测 (mean_volume_db, max_freeze_s)；量不到的那项为 None。

    与 verify_modes 的两条单项命令参数逐字一致，只是合进同一遍（volumedetect
    挂音频、freezedetect 挂视频，同写 -f null）。`-map 0:a:0?` 的可选映射保证
    无音轨文件不会让整条命令失败——那时 mean_volume 缺行解析为 None，冻结帧
    照常可测。命令跑不起来/解码失败给 (None, None)：这是「量不到」，不是
    「静音/冻结」的判定，两项各归 null 灰。
    """
    try:
        completed = subprocess.run(  # noqa: S603
            [
                resolve_ffmpeg(),
                "-hide_banner",
                "-nostats",
                "-i",
                str(video),
                "-map",
                "0:v:0",
                "-vf",
                _FREEZE_VF,
                "-map",
                "0:a:0?",
                "-af",
                "volumedetect",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except OSError as exc:
        return AudioVideoMeasurement(None, None, f"ffmpeg 启动失败: {exc}")
    except subprocess.TimeoutExpired:
        return AudioVideoMeasurement(None, None, f"ffmpeg 测量超时（{timeout_s:g}s）")
    if completed.returncode != 0:
        return AudioVideoMeasurement(None, None, f"ffmpeg 退出码 {completed.returncode}")
    if not completed.stderr.strip():
        return AudioVideoMeasurement(None, None, "ffmpeg 测量输出为空")
    mean_match = _MEAN_VOLUME_RE.search(completed.stderr)
    mean_volume_db = float(mean_match.group(1)) if mean_match is not None else None
    freezes = [float(value) for value in _FREEZE_DURATION_RE.findall(completed.stderr)]
    # 命令成功而没有任何 freeze_duration 行 = 真的没测出静止段，是 0.0 不是缺测
    return AudioVideoMeasurement(mean_volume_db, max(freezes, default=0.0))


def measure_audio_video(
    video: Path, *, timeout_s: float = 900.0
) -> AudioVideoMeasurement:
    """旧二元组入口；返回值仍是可解包/可比较的二元组，并额外携带 reason。"""
    return measure_audio_video_result(video, timeout_s=timeout_s)


def check_duration(
    measured_s: float | None,
    budget_s: float | None,
    *,
    segment_count: int = 0,
) -> dict[str, Any]:
    """时长达标：实测 vs Σ 时间轴声明时长，阈值 max(8%, 3s)（与 _audit_duration 同判）。

    `segment_count` 提供时按段追加**台词保护区外扩余量**（每段 ≤0.45s：切点避字
    会合法外移，逐段累积对快切形态不可忽略——真机 highlight 14 段累计 +5.5s
    曾被误判时长不达标）。预算与余量都拿不到（方案已删/时间轴为空）或实测
    拿不到都归 null——「—」，不猜。
    """
    if measured_s is None or budget_s is None or budget_s <= 0:
        return {"pass": None}
    tolerance = max(
        budget_s * film_assembly.AUDIT_DURATION_REL_TOLERANCE,
        film_assembly.AUDIT_DURATION_ABS_TOLERANCE_S,
        segment_count * _SEGMENT_PROTECT_SLACK_S,
    )
    return {
        "pass": abs(measured_s - budget_s) <= tolerance,
        "measured_s": round(measured_s, 2),
        "budget_s": round(budget_s, 2),
        "tolerance_s": round(tolerance, 2),
    }


def check_narration(has_audio: bool, mode: str, planned_segments: int | None) -> dict[str, Any]:
    """含配音：音轨存在是底线；解说类模式还要求方案里真有旁白段（floor 同 verify_modes）。"""
    expected = EXPECT_NARRATION.get(mode, "many")
    if expected == "none":
        return {"pass": has_audio, "has_audio": has_audio, "expected": expected}
    floor = _NARRATION_FLOOR.get(expected, 2)
    if planned_segments is None:
        # 解说类却查不到方案（被删/校验失败）：底线项量得出、判据项量不出，归 null
        return {"pass": None, "has_audio": has_audio, "expected": expected, "floor": floor}
    return {
        "pass": has_audio and planned_segments >= floor,
        "has_audio": has_audio,
        "expected": expected,
        "planned_segments": planned_segments,
        "floor": floor,
    }


def check_silence(
    mean_volume_db: float | None, has_audio: bool, *, reason: str | None = None
) -> dict[str, Any]:
    """无静音段：整片 mean_volume ≥ -70dB。无音轨 = 整片皆静音，直接红（这不是缺测）。

    `threshold_db` 随读数一起进回执：判据只在服务端定义一处（verify_gate 要打印
    「越界项与阈值」，阈值不能由调用方另抄一份）。
    """
    if not has_audio:
        return {"pass": False, "reason": "无音轨", "threshold_db": MIN_MEAN_VOLUME_DB}
    if mean_volume_db is None:
        return {
            "pass": None,
            "reason": reason or "响度量不到",
            "threshold_db": MIN_MEAN_VOLUME_DB,
        }
    return {
        "pass": mean_volume_db >= MIN_MEAN_VOLUME_DB,
        "mean_volume_db": mean_volume_db,
        "threshold_db": MIN_MEAN_VOLUME_DB,
    }


def check_freeze(max_freeze_s: float | None, *, reason: str | None = None) -> dict[str, Any]:
    """无长冻结帧：最长静止段 < 2.0s（verify_modes 用 >= 判红，此处取其反面）。"""
    if max_freeze_s is None:
        return {"pass": None, "reason": reason or "画面量不到", "threshold_s": MAX_FREEZE_S}
    return {
        "pass": max_freeze_s < MAX_FREEZE_S,
        "max_freeze_s": max_freeze_s,
        "threshold_s": MAX_FREEZE_S,
    }


#: 音轨比画面短的容差：视频轨自带 ≤1 帧的 mux 零头（实测 +0.008…+0.058s/段），
#: 0.5s 之内不算缺陷；超过就是「片尾还在放画面，声音已经没了」。
AUDIO_COVERAGE_TOL_S = 0.5


def check_audio_coverage(delta_s: float | None, *, reason: str | None = None) -> dict[str, Any]:
    """音轨覆盖到片尾：|视频轨 − 音轨| ≤ 0.5s。

    为什么单列这一项：silencedetect 只看得见「音轨里的静音段」，音轨提前结束时
    它没有样本可报——成片尾巴 2.5 秒无声在旧体检里完全隐形（本项目真实形态：
    侧链压缩按旁白结束时刻收尾，把压底后的原声一起截断）。这一项量的是两轨的
    长度差，不是波形内容，所以补得上那个盲区。
    """
    if delta_s is None:
        return {"pass": None, "reason": reason or "分轨时长量不到"}
    return {"pass": abs(delta_s) <= AUDIO_COVERAGE_TOL_S, "delta_s": delta_s}


# 成片文字落位的容差：承诺带半高 + 这一项。OCR 框贴着字面走，量的是墨迹不是盒，
# 描边/阴影带来的边界抖动取 2% 画面高（≈38px@1920）——再小就被抽帧采样噪声吃掉。
_CAPTION_CENTER_TOL = 0.02


def measure_caption_band(
    video: Path,
    *,
    work_dir: Path,
    duration_s: float,
    ocr: subtitle_ocr.OcrCallable | None = None,
) -> tuple[float, float] | None:
    """成片里 OCR 到的台词文字带（top/bottom 占成片高）；量不到给 None。

    直接复用分析层那条探测线（10 探针帧投票），不另造一套判据。OCR 依赖没装、
    抽帧失败、成片确实一个字都没有——一律 None：那是「量不到」，不是「落位错」。
    """
    try:
        return subtitle_ocr.detect_band(
            video, work_dir, duration_s=duration_s, ocr=ocr
        )
    except Exception:  # noqa: BLE001 - 画面侧度量绝不炸掉整张成绩单
        return None


def measure_caption_rows(
    video: Path,
    *,
    work_dir: Path,
    duration_s: float,
    ocr: subtitle_ocr.OcrCallable | None = None,
) -> list[tuple[float, subtitle_ocr.FrameResult]] | None:
    """成片探针帧的**逐帧** OCR 读数（带定位与残字检测共用同一次采样）；量不到 None。

    比 measure_caption_band 多回传逐帧明细：带定位只要包络，残字影子项要的是
    「每帧带内有几簇文字」，一次探针喂两个消费端（10 帧 OCR 不做两遍）。
    OCR 依赖没装、抽帧失败——一律 None（量不到不是检出残留）。
    """
    if ocr is None:
        try:
            ocr = subtitle_ocr._rapidocr()
        except Exception:  # noqa: BLE001 - 依赖缺失是量不到，不是检出
            return None
    try:
        rows = subtitle_ocr._probe_frames(video, work_dir, duration_s, ocr)
    except Exception:  # noqa: BLE001
        return None
    return rows or None


# avsync 采样参数：三点位（15%/50%/80%）、窗口 2s（成片）/3s（源）、采样率 16k
_AVSYNC_FRACTIONS = (0.15, 0.5, 0.85)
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

    measured_spans（批5）：渲染层实测段对照（encoder._segment_offsets 的记录：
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


def check_avsync(offsets_ms: list[float] | None) -> dict[str, Any]:
    """音画同步（T1 质批）：三点互相关偏移的中位数与离散度均 ≤40ms 才算过。

    信息项不改四项徽章口径（影子模式起步）；样本不足两点归 null——「—」，不猜。
    """
    if not offsets_ms or len(offsets_ms) < 2:
        return {"pass": None}
    offsets = sorted(offsets_ms)
    median = offsets[len(offsets) // 2]
    dispersion = max(offsets) - min(offsets)
    return {
        "pass": abs(median) <= _AVSYNC_TOL_S * 1000 and dispersion <= _AVSYNC_TOL_S * 1000,
        "median_ms": round(median, 1),
        "dispersion_ms": round(dispersion, 1),
        "samples": len(offsets_ms),
    }


def measure_avsync_offsets(
    video: Path,
    samples: list[tuple[float, str, float]],
    episode_paths: dict[str, str],
) -> list[float] | None:
    """逐采样点抽成片/源音频窗做互相关；少于两个有效偏移返回 None（诚实灰）。
    任一集源文件不在盘上同样降级——测量是增强不是义务。"""
    offsets: list[float] = []
    for film_t, episode_id, source_t in samples:
        source_path = episode_paths.get(episode_id)
        if not source_path or not Path(source_path).is_file():
            continue
        film_win = _extract_pcm_window(video, film_t - _AVSYNC_FILM_WIN_S / 2, _AVSYNC_FILM_WIN_S)
        source_win = _extract_pcm_window(
            Path(source_path), source_t - _AVSYNC_SOURCE_WIN_S / 2, _AVSYNC_SOURCE_WIN_S
        )
        if film_win is None or source_win is None:
            continue
        lag = _correlation_lag_s(film_win, source_win)
        if lag is None:
            continue
        offsets.append(round(lag * 1000, 1))
    return offsets if len(offsets) >= 2 else None


def check_ending(
    end_s: float | None,
    lines: list[tuple[float, float, str]] | None,
) -> dict[str, Any]:
    """结尾词级出点（T1 质批）：成片最后一刀切在**原声对白**的什么位置。

    出点落在句内=话被拦腰（mid_line）；末句非句末标点且下一句 0.6s 内接上=
    悬念问句切在问前答没录进来（mid_sentence）。信息项不改四项徽章；
    无时间轴/无台词数据的集归 null——「—」，不猜。
    """
    if end_s is None or not lines:
        return {"pass": None}
    ordered = sorted(lines)
    for s0, s1, text in ordered:
        if s0 < end_s < s1:
            return {
                "pass": False,
                "reason": "mid_line",
                "end_s": round(end_s, 2),
                "line": (text or "").strip()[:20],
            }
    before = [item for item in ordered if item[1] <= end_s]
    if not before:
        return {"pass": None}
    last = before[-1]
    tail = (last[2] or "").strip()
    if tail and tail[-1] not in "。！？…」』”）":
        after = [item for item in ordered if item[0] > last[1]]
        if after and after[0][0] - last[1] <= 0.6:
            return {"pass": False, "reason": "mid_sentence", "end_s": round(end_s, 2)}
    return {"pass": True}


def check_caption_placement(
    measured: tuple[float, float] | None,
    expected: tuple[float, float] | None,
) -> dict[str, Any]:
    """画面侧那一项：成片实测的文字中心，盖在承诺覆盖的源台词带上吗。

    与出片前的静态闸分工不同：闸在 ASS 里反解每一行的墨迹区间（事前、逐行、
    漂了不出片），这里量的是**成品像素**（事后）——所以 scale/pad/delogo/
    letterbox 折算这些「生成端算对了但画面被后续环节挪走」的形状才有数。

    判据 `|实测中心 - 承诺中心| ≤ 承诺带半高 + _CAPTION_CENTER_TOL`：中心落在带内
    （含抖动余量）就算盖住，**贴边也算**。承诺由调用端按 `coverage_promised` 过滤后
    才传进来，这里不再判形状——两处判据会漂。四个 top/bottom 与两个长度项都是**画面高
    占比**（不是秒，故不带 `_s` 后缀；`cover_tolerance` 与时长项的 `tolerance_s`
    不同单位）。
    """
    if expected is None:
        return {"pass": None, "reason": "无覆盖承诺"}
    if measured is None:
        return {"pass": None, "reason": "成片文字未量到"}
    measured_center = (measured[0] + measured[1]) / 2
    expected_center = (expected[0] + expected[1]) / 2
    # 判定读成绩单里那三个小数：结论必须能从记录复算出来，否则观众会看到
    # 「两个数一模一样却判红」。差值本来就只精确到千分高（≈2px@1920），
    # 先四舍五入再比，不改变任何真实结论，只让「贴边算盖住」这条线可验证。
    center_offset = round(measured_center - expected_center, 3)
    cover_tolerance = round((expected[1] - expected[0]) / 2 + _CAPTION_CENTER_TOL, 3)
    return {
        "pass": abs(center_offset) <= cover_tolerance,
        "measured_top": round(measured[0], 3),
        "measured_bottom": round(measured[1], 3),
        "expected_top": round(expected[0], 3),
        "expected_bottom": round(expected[1], 3),
        "center_offset": center_offset,
        "cover_tolerance": cover_tolerance,
    }


_ITEMS = ("duration", "narration", "silence", "freeze")

# 残字影子判据：带容差与逐帧行聚簇的纵向间隔。带容差取带外沿一档（批1 band 吸收
# 的目标形态正是带外沿残字）；行聚簇间隔 2% 画布高 ≈ 行间空隙的下限——两行字幕
# （行距 ~0.11）与「残字+我们的字」分离簇都要分开数。
_RESIDUE_BAND_TOL = 0.04
_RESIDUE_ROW_GAP = 0.02


def check_caption_residue(
    probe_rows: list[tuple[float, subtitle_ocr.FrameResult]] | None,
    caption_band: tuple[float, float] | None,
) -> dict[str, Any]:
    """影子项：成片带内是否出现「我们的字幕之外」的第二簇文字（原字残留候选）。

    判据刻意粗（跨片攒数据用）：带内文字按纵向重叠聚簇，一帧簇数 ≥2 记一次
    候选。已知盲区——残字与我们的字幕纵向恰好叠住时并成一簇，量不出；锐利
    判据（文本匹配「读数是不是我们烧的那行字」）等影子数据证明粗判据不够再上。
    `pass` 恒 None（影子模式不改四项徽章口径，avsync 82474a1 同款纪律）。
    """
    if not probe_rows or caption_band is None:
        return {"pass": None, "reason": "未采样或无覆盖承诺"}
    band_top = caption_band[0] - _RESIDUE_BAND_TOL
    band_bottom = caption_band[1] + _RESIDUE_BAND_TOL
    band_frames = 0
    residue_frames = 0
    samples: list[dict[str, Any]] = []
    for film_t, boxes in probe_rows:
        rows = sorted(
            (float(top), float(bottom), str(text))
            for text, top, bottom, _conf in boxes
            if float(bottom) >= band_top and float(top) <= band_bottom
        )
        if not rows:
            continue
        band_frames += 1
        clusters = 0
        last_bottom: float | None = None
        for top, bottom, _text in rows:
            if last_bottom is None or top - last_bottom > _RESIDUE_ROW_GAP:
                clusters += 1
            last_bottom = bottom if last_bottom is None else max(last_bottom, bottom)
        if clusters >= 2:
            residue_frames += 1
            if len(samples) < 5:
                samples.append(
                    {
                        "film_t": round(film_t, 2),
                        "rows": [text[:20] for _t, _b, text in rows],
                    }
                )
    return {
        "pass": None,
        "band_frames": band_frames,
        "residue_frames": residue_frames,
        "samples": samples,
    }


def overall_state(checks: dict[str, Any]) -> str:
    """汇总态（selfcheck_state 列的词表）：passed=四项全绿 / failed=任一红 / partial=其余。

    partial 覆盖「有灰项且无红项」的全部组合（含四项全 null）：量不全的片子
    不冒充通过，也不冤枉成失败。

    `caption_placement` 刻意不在 `_ITEMS` 里：四项是既有交付徽章的口径，画面侧
    那一项是这一批新加的实测，红不该把一张「四项全绿」的成绩单整体改色——它自己
    有徽章位置呈现。
    """
    flags = [checks[name]["pass"] for name in _ITEMS]
    if any(flag is False for flag in flags):
        return "failed"
    if all(flag is True for flag in flags):
        return "passed"
    return "partial"


def measure_opening_audio(video: Path, *, window_s: float = OPENING_WINDOW_S) -> float | None:
    """开场窗口的 mean_volume（只解码前 window_s 秒，成本忽略）；量不到 None。"""
    try:
        completed = subprocess.run(  # noqa: S603
            [
                resolve_ffmpeg(),
                "-hide_banner",
                "-nostats",
                "-t",
                f"{window_s:.2f}",
                "-i",
                str(video),
                "-map",
                "0:a:0?",
                "-af",
                "volumedetect",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60.0,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    found = _MEAN_VOLUME_RE.search(completed.stderr or "")
    return float(found.group(1)) if found else None


def check_opening(mean_db: float | None, mode: str) -> dict[str, Any] | None:
    """开场 3 秒质检（W4）：narration 模式前窗应有旁白开口——静默黑洞（文案
    没落位/渲染错）判红带实测数；原声模式开场自有节奏，灰不判。"""
    if EXPECT_NARRATION.get(mode) == "none":
        return None
    if mean_db is None:
        return None
    has_sound = mean_db > OPENING_MIN_MEAN_DB
    return {
        "pass": has_sound,
        "window_s": OPENING_WINDOW_S,
        "mean_volume_db": round(mean_db, 1),
        "reason": (
            f"开场 {OPENING_WINDOW_S:.0f}s 有可闻声（mean {mean_db:.1f} dB）"
            if has_sound
            else f"开场静默黑洞：前 {OPENING_WINDOW_S:.0f}s mean {mean_db:.1f} dB，"
            "无旁白开口——检查文案落位或渲染"
        ),
    }


#: 响度复核实测的判定线（LU）：`loudness.py` 已硬失败守门，这里只事后复算「贴没贴目标」。
LOUDNESS_DEVIATION_MAX_LU = 0.5


def check_loudness(video: Path, target: tuple[float, float] | None) -> dict[str, Any] | None:
    """响度实测读数（v3 影子项，**不进 `_ITEMS`**）。v5 补 `pass`（`|deviation_lu| ≤ 0.5`）：
    agent/CLI 只读一个布尔就能判「能不能交」，阈值不在 skill 里重写。量不到写 None。
    """
    if target is None:
        return None
    try:
        m = loudness.measure_integrated_lufs(video)
    except loudness.LoudnessError:
        return None
    deviation = round(abs(m.integrated_lufs - target[0]), 2)
    return {
        "status": "measured",
        "pass": deviation <= LOUDNESS_DEVIATION_MAX_LU,
        "limit_lu": LOUDNESS_DEVIATION_MAX_LU,
        "measured_i": round(m.integrated_lufs, 2),
        "measured_tp": round(m.true_peak_dbtp, 2),
        "lra": round(m.lra, 2),
        "target_i": target[0],
        "target_tp": target[1],
        "deviation_lu": deviation,
    }


def run(
    video: Path,
    *,
    measured_s: float | None,
    has_audio: bool,
    mode: str,
    budget_s: float | None,
    planned_segments: int | None,
    segment_count: int = 0,
    caption_band: tuple[float, float] | None = None,
    work_dir: Path | None = None,
    ending_end_s: float | None = None,
    ending_lines: list[tuple[float, float, str]] | None = None,
    avsync_samples: list[tuple[float, str, float]] | None = None,
    episode_paths: dict[str, str] | None = None,
    loudness_target: tuple[float, float] | None = None,
    dedup_jitter: bool = False,
) -> dict[str, Any]:
    """四项全测 + 画面侧落位实测，返回落库形状的成绩单（json.dumps 后进 export_jobs.selfcheck）。

    measured_s/has_audio 来自调用方已有的 probe 结果（零额外成本）；解码测量只有
    mean_volume 与冻结帧两项，合并一遍。
    `caption_band` 是调用端按 `coverage_promised` 过滤后的**覆盖承诺**（源台词带）：
    只有真承诺了才付成片 OCR 的账（10 探针帧），没承诺/没 work_dir 直接灰，不猜。
    v2 增 `caption_residue` 影子项（带内第二簇文字=原字残留候选）：只攒数据不改
    徽章，判红阈值等跨片数据到位再定（avsync 影子→门禁同一纪律）。
    v4 增 `dedup_jitter` 如实记录（2026-11-18 业主裁决）：逐片段微扰动默认关、
    显式开关——成片做过没做过扰动，发布清单里可自证。
    v5 增 `contact_sheet`：默认空串（=没生成），由 api 层拼图成功后回填，键恒在。
    """
    measured = measure_audio_video(video)
    mean_volume_db, max_freeze_s = measured
    measurement_reason = getattr(measured, "reason", None)
    opening_mean_db = measure_opening_audio(video)
    measured_caption: tuple[float, float] | None = None
    probe_rows: list[tuple[float, subtitle_ocr.FrameResult]] | None = None
    if caption_band is not None and work_dir is not None and measured_s:
        # 一次探针 OCR 双消费：包络给落位判据，逐帧簇数给残字影子项
        probe_rows = measure_caption_rows(video, work_dir=work_dir, duration_s=measured_s)
        if probe_rows:
            picked = subtitle_ocr._pick_band([boxes for _t, boxes in probe_rows])
            # detect_band 的同款出口形状：_Band → (float, float) 元组
            measured_caption = None if picked is None else (float(picked.top), float(picked.bottom))
    offsets = (
        measure_avsync_offsets(video, avsync_samples or [], episode_paths or {})
        if avsync_samples and episode_paths
        else None
    )
    payload = {
        "version": 5,
        "dedup_jitter": bool(dedup_jitter),
        "checked_at": now_ms(),
        "contact_sheet": "",  # 拼图由 api 层生成后回填（空串=没生成）；键恒在，schema 三方才对得上
        "duration": check_duration(measured_s, budget_s, segment_count=segment_count),
        "narration": check_narration(has_audio, mode, planned_segments),
        "silence": check_silence(mean_volume_db, has_audio, reason=measurement_reason),
        "freeze": check_freeze(max_freeze_s, reason=measurement_reason),
        "caption_placement": check_caption_placement(measured_caption, caption_band),
        "caption_residue": check_caption_residue(probe_rows, caption_band),
        "safe_zone": check_safe_zone(caption_band),
        "ending": check_ending(ending_end_s, ending_lines),
        "loudness": check_loudness(video, loudness_target),
        "opening": check_opening(opening_mean_db, mode),
        "avsync": check_avsync(offsets),
    }
    return payload
