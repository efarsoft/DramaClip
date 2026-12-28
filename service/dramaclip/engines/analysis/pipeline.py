"""单集分析管线：抽音频 → ASR → 场景 → 音频特征（原案第三章第一层）。

转写完成后的产物级体检（时间轴坍缩检测）在这里做而不是各引擎里：判据对全部
引擎通用（本地 funasr / whisper / 云端切片都可能有坏产物），而且 pipeline 拿得到
整条转写结果与全片时长——引擎层只见自己的片段。
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path

from dramaclip.engines.analysis import audio_analyzer, scene_detector, sep
from dramaclip.engines.analysis.asr import cloud_telemetry
from dramaclip.engines.analysis.models import (
    AsrSegment,
    AudioFeatures,
    EpisodeRawAnalysis,
    SceneInfo,
)
from dramaclip.engines.analysis.transcriber import AsrEngine
from dramaclip.infra.cloud_errors import classify_cloud_error
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

ProgressReporter = Callable[[float, str], None]

_COLLAPSE_MIN_SEGMENTS = 20
"""段数下限：台词稀疏的集本来段就少，少量段挤在一起是正常场景。"""

_COLLAPSE_SPAN_S = 15.0
"""坍缩窗：《颠勺》EP1 实锤 46 段挤 0–11.58s；段总跨度低于这个窗（且远小于全片）
＝字级时间戳失去真实锚、全挤进首个转写单元的特征形态。"""


def _wav_duration_s(wav_path: Path) -> float:
    """wav 时长（秒）；读不到返回 0，坍缩检测按「无法判定」跳过。"""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return wf.getnframes() / wf.getframerate()
    except (OSError, wave.Error):
        return 0.0


def _duration_shift_ok(cleaned: Path, source: Path) -> bool:
    """干声与原始音轨时长是否对得上。

    对不上就判不可用：时间轴会整体偏移，字幕、台词保护区、台词无字幕检测全部
    跟着错位——宁可这一集不剥人声。
    """
    a, b = _wav_duration_s(cleaned), _wav_duration_s(source)
    return a > 0 and b > 0 and abs(a - b) <= sep.MAX_SHIFT_S


def collapse_warning(segments: list[AsrSegment], duration_s: float) -> str | None:
    """时间轴坍缩特征：大量段挤进开头窄窗（远小于全片）。

    不拦流程只留痕——坏时间轴的后果在下游可见（字幕错位、台词保护区错位），
    但分析层没有更好的时间轴可换，能做的是把「这份转写不可信」如实告诉用户。
    """
    if len(segments) < _COLLAPSE_MIN_SEGMENTS:
        return None
    span = max(seg.end for seg in segments) - min(seg.start for seg in segments)
    if duration_s > 0 and span > min(_COLLAPSE_SPAN_S, duration_s * 0.1):
        return None
    window = f"{span:.1f}s" if span > 0 else "0s"
    detail = f"（全片 {duration_s:.0f}s）" if duration_s > 0 else ""
    return (
        f"转写时间轴疑似坍缩：{len(segments)} 段全挤在 {window} 内{detail}"
        "——字幕/台词锚点不可信，说话人标签已一并丢弃，建议切云端 ASR 重析本集"
    )


def source_signature(video_path: Path, *, ocr_channel: bool = True) -> str | None:
    """源文件签名（B8 失效判据）：md5(path|size|mtime_ns|ocr_channel)；文件缺失返回 None。

    为何三元够用：同路径、同字节大小、同纳秒 mtime 但内容不同的概率可忽略——
    替换文件必然改 mtime，截断/追加必然改 size。不纳入 shots/scenes digest 是因为
    镜头列表本身是分析的产物，签名依赖分析结果会构成循环（判失效前先要有效结果）。
    ocr_channel（OCR 通道可用性）参与签名：通道缺失时产物是纯 ASR 降级版，
    依赖装好后签名失配即强制重算，降级结果不会永久滞留。
    """
    try:
        stat = video_path.stat()
    except OSError:
        return None
    basis = f"{video_path}|{stat.st_size}|{stat.st_mtime_ns}|{int(ocr_channel)}"
    return hashlib.md5(basis.encode("utf-8")).hexdigest()


def extract_audio(
    video_path: Path, wav_path: Path, cancel: threading.Event | None = None
) -> None:
    """抽 16k 单声道 wav 到工作目录。"""
    runner.run(
        runner.extract_audio_args(str(video_path), str(wav_path)),
        timeout_s=600,
        cancel=cancel,
    )


def _emit_asr_stats(
    stats_sink: Callable[[dict[str, object]], None] | None,
    transcriber: AsrEngine,
    *,
    segments: list[AsrSegment],
    wall_s: float,
    audio_s: float,
    vocals_separated: bool,
    vocals_requested: bool = False,
    vocals_outcome: str = "disabled",
    vocals_wall_s: float = 0.0,
    vocals_error: str = "",
    cloud: dict[str, object] | None = None,
) -> None:
    """把一次 ASR 转写的规模与耗时作为可聚合标量发出；纯观测，不影响转写结果。

    引擎分类取最近一次算力回执的 component（云端/本地），取不到记 unknown；
    不直接拼引擎名，避免把自定义端点或模型标识带进指标文件。

    vocals_* 描述转写前的人声分离：请求与否、结果分类（新跑/复用/异常回退/
    时长不符弃用）、墙钟与异常类名；异常文本可能含路径，不进指标。

    cloud 为云端 ASR 调用级计数（切片数/空片/网络重试/单片耗时），仅云端引擎
    且本次确有切片时由批次作用域提供；本地引擎传 None，不产生 cloud_* 零值字段。
    """
    if stats_sink is None:
        return
    component = "unknown"
    try:
        report = transcriber.compute()
    except Exception:  # noqa: BLE001 - 指标旁路不得反咬分析主流程
        report = None
    if report is not None:
        component = str(getattr(report, "component", "") or "unknown")
    chars = sum(len(str(getattr(seg, "text", "") or "")) for seg in segments)
    payload: dict[str, object] = {
        "component": component,
        "wall_s": round(float(wall_s), 3),
        "audio_s": round(float(audio_s or 0.0), 3),
        "segments": len(segments),
        "chars": chars,
        "vocals_separated": bool(vocals_separated),
        "vocals_requested": bool(vocals_requested),
        "vocals_outcome": str(vocals_outcome),
        "vocals_wall_s": round(float(vocals_wall_s or 0.0), 3),
        "vocals_error": str(vocals_error or ""),
    }
    if cloud:
        # 键已由云端计数器统一加 cloud_ 前缀，且全是数值标量。
        payload.update(cloud)
    stats_sink(payload)


def _cloud_chunks(snapshot: dict[str, object]) -> int:
    value = snapshot.get("cloud_chunks", 0)
    return value if isinstance(value, int) else 0


def _emit_asr_failure(
    failure_sink: Callable[[dict[str, object]], None] | None,
    transcriber: AsrEngine,
    *,
    wall_s: float,
    error: BaseException,
    cloud: dict[str, object] | None,
) -> None:
    """转写抛错时发一条失败画像；指标旁路自身异常不得掩盖原始转写错误。

    用户取消（cancelled）不算云端失败，直接不发。错误只记类别/HTTP 状态与云端
    切片计数，不记异常正文（可能含端点或密钥）。
    """
    if failure_sink is None or getattr(error, "cancelled", False):
        return
    component = "unknown"
    try:
        report = transcriber.compute()
    except Exception:  # noqa: BLE001 - 回执失败不影响错误上报
        report = None
    if report is not None:
        component = str(getattr(report, "component", "") or "unknown")
    error_kind, http_status = classify_cloud_error(error)
    payload: dict[str, object] = {
        "component": component,
        "wall_s": round(max(0.0, float(wall_s)), 3),
        "error_kind": error_kind,
    }
    if http_status is not None:
        payload["http_status"] = http_status
    if cloud:
        payload.update(cloud)
    try:
        failure_sink(payload)
    except Exception:  # noqa: BLE001 - 记账失败只留调试痕迹，原异常继续上抛
        _LOGGER.debug("ASR 失败指标回调异常", exc_info=True)


def _emit_stage(
    stage_sink: Callable[[str, float], None] | None, name: str, seconds: float
) -> None:
    """把一个内部子阶段墙钟发给调用方记账；指标旁路异常不得反咬分析主流程。"""
    if stage_sink is None:
        return
    try:
        stage_sink(name, round(max(0.0, float(seconds)), 3))
    except Exception:  # noqa: BLE001 - 记账失败只留调试痕迹
        _LOGGER.debug("分析阶段耗时回调失败：%s", name, exc_info=True)


def _transcribe_tracked(
    transcriber: AsrEngine,
    wav_path: Path,
    language: str,
    hotwords: str,
    failure_sink: Callable[[dict[str, object]], None] | None = None,
) -> tuple[list[AsrSegment], float, dict[str, object] | None]:
    """调用 ASR，返回分段、墙钟与云端调用计数；本地引擎 cloud 为 None。

    没有热词槽的引擎（如 SenseVoice）收到热词会直接拒绝，按能力位清空；热词仍
    供后续转写精炼使用，不受这里影响。云端切片/网络重试在 cloud_asr_batch 作用域
    内由引擎自行累计，作用域退出前取快照；调用返回后墙钟即确定，与后续坍缩告警
    等后处理无关。转写抛错时先发失败画像再原样上抛（取消除外）。
    """
    engine_hotwords = hotwords
    if hotwords.strip() and not getattr(transcriber, "supports_hotwords", True):
        _LOGGER.warning("%s 不支持热词，热词表未用于本次转写", transcriber.name)
        engine_hotwords = ""
    started = time.perf_counter()
    with cloud_telemetry.cloud_asr_batch() as counters:
        try:
            segments = transcriber.transcribe(
                wav_path, language=language, hotwords=engine_hotwords
            )
        except Exception as exc:
            failed_snapshot = counters.snapshot()
            _emit_asr_failure(
                failure_sink,
                transcriber,
                wall_s=time.perf_counter() - started,
                error=exc,
                cloud=(
                    failed_snapshot if _cloud_chunks(failed_snapshot) > 0 else None
                ),
            )
            raise
        snapshot = counters.snapshot()
    wall_s = time.perf_counter() - started
    cloud = snapshot if _cloud_chunks(snapshot) > 0 else None
    return segments, wall_s, cloud


def _scene_and_audio_features(
    video_path: Path,
    wav_path: Path,
    *,
    cached_scenes: list[SceneInfo] | None,
    cached_audio: AudioFeatures | None,
    stage_sink: Callable[[str, float], None] | None,
    emit: ProgressReporter,
) -> tuple[list[SceneInfo], AudioFeatures]:
    """检测或复用场景/音频特征；二者都只依赖原始视频与音轨。"""
    if cached_scenes is not None:
        scenes = cached_scenes
    else:
        emit(0.55, "场景切割")
        scene_started = time.perf_counter()
        scenes = scene_detector.merge_scenes(scene_detector.detect_scenes(video_path))
        _emit_stage(stage_sink, "场景检测", time.perf_counter() - scene_started)

    if cached_audio is not None:
        audio = cached_audio
    else:
        emit(0.75, "音频特征")
        audio_started = time.perf_counter()
        audio = audio_analyzer.analyze_audio(wav_path)
        _emit_stage(stage_sink, "音频特征", time.perf_counter() - audio_started)
    return scenes, audio


def analyze_episode(
    video_path: Path,
    work_dir: Path,
    transcriber: AsrEngine,
    language: str,
    *,
    cancel: threading.Event | None = None,
    report: ProgressReporter | None = None,
    hotwords: str = "",
    separate_vocals: bool = False,
    stats_sink: Callable[[dict[str, object]], None] | None = None,
    stage_sink: Callable[[str, float], None] | None = None,
    failure_sink: Callable[[dict[str, object]], None] | None = None,
    cached_scenes: list[SceneInfo] | None = None,
    cached_audio: AudioFeatures | None = None,
) -> EpisodeRawAnalysis:
    """执行单集第一层分析。cancel 置位在步骤间隙生效。

    `separate_vocals` 打开时，先剥出人声轨再送 ASR（短剧全程压 BGM，剥了更准）；
    失败、时长对不上、或运行时缺失都回退原音轨并留痕，不影响本集继续跑。
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_path = work_dir / f"{video_path.stem}.wav"

    def _cancelled() -> bool:
        return cancel is not None and cancel.is_set()

    def _emit(percent: float, message: str) -> None:
        if report is not None:
            report(percent, message)

    _emit(0.02, "提取音频")
    extract_started = time.perf_counter()
    extract_audio(video_path, wav_path, cancel)
    _emit_stage(stage_sink, "抽音频", time.perf_counter() - extract_started)
    if _cancelled():
        raise runner.FfmpegError("已取消", cancelled=True)
    warnings: list[str] = []
    # 转写输入：开关关着就是原音轨（零成本）；开着但失败/时长对不上也回退原音轨。
    # 场景切割与音频特征永远吃原音轨——它们要的是整条声轨，不是干声。
    asr_wav = wav_path
    # 人声分离阶段画像：默认 disabled；开启后区分新跑/缓存复用/异常回退/时长不符弃用，
    # 让“分离值不值得默认开、回退率与缓存命中率”能从真机指标回收，而不是凭感觉调。
    vocals_requested = bool(separate_vocals)
    vocals_outcome = "disabled"
    vocals_wall_s = 0.0
    vocals_error = ""
    if separate_vocals:
        _emit(0.08, "人声分离")
        sep_started = time.perf_counter()
        picked = sep.asr_input(wav_path, enabled=True)
        vocals_wall_s = time.perf_counter() - sep_started
        if picked.note is not None:
            vocals_outcome = "error"
            vocals_error = picked.error_kind or "error"
            warnings.append(f"人声分离已回退：{picked.note}")
        elif _duration_shift_ok(picked.path, wav_path):
            vocals_outcome = "reused" if picked.reused else "separated"
            asr_wav = picked.path
        else:
            # 分离本身成功，但干声与原轨时长对不上：为保字幕时间轴仍喂原音轨。
            vocals_outcome = "shift_rejected"
    _emit_stage(stage_sink, "人声分离", vocals_wall_s)
    _emit(0.2, f"ASR 转写（{transcriber.name}）")
    asr_segments, asr_wall_s, cloud_stats = _transcribe_tracked(
        transcriber, asr_wav, language, hotwords, failure_sink=failure_sink
    )
    _emit_stage(stage_sink, "ASR转写", asr_wall_s)
    audio_s = _wav_duration_s(wav_path)
    # 转写成功即记账：随后的取消/坍缩告警/场景阶段失败都不该让这次 ASR 耗时丢失。
    _emit_asr_stats(
        stats_sink,
        transcriber,
        segments=asr_segments,
        wall_s=asr_wall_s,
        audio_s=audio_s,
        vocals_separated=asr_wav != wav_path,
        vocals_requested=vocals_requested,
        vocals_outcome=vocals_outcome,
        vocals_wall_s=vocals_wall_s,
        vocals_error=vocals_error,
        cloud=cloud_stats,
    )
    if _cancelled():
        raise runner.FfmpegError("已取消", cancelled=True)
    collapse = collapse_warning(asr_segments, audio_s)
    if collapse is not None:
        warnings.append(collapse)
        # 塌缩=时间轴失去真实锚：说话人归属按时间重叠算（《颠勺》EP1 形态下归属
        # 全错），错误标签会顺着 [角色X] 前缀流进编剧/文案 prompt 污染人物关系——
        # 丢标签回退纯文本（无标签只是少信息，错标签是假信息）。
        for seg in asr_segments:
            seg.speaker = None
    scenes, audio = _scene_and_audio_features(
        video_path,
        wav_path,
        cached_scenes=cached_scenes,
        cached_audio=cached_audio,
        stage_sink=stage_sink,
        emit=_emit,
    )
    _emit(1.0, "分析完成")
    # 分析 wav 用完即删（稳定收尾批）：整集 16k wav 每集几十 MB，剧集越多
    # 积得越快——磁盘单调涨满后 sqlite 全线炸。下游（转写/特征/坍缩检测）
    # 此处已全部消费完，产物在 DB 里，盘上这份没有复用价值（重跑会重抽）。
    with contextlib.suppress(OSError):
        wav_path.unlink(missing_ok=True)
    # 干声是派生物：原音轨删了它就没有失效锚点，留着只会白占几十 MB/集。
    if asr_wav != wav_path:
        with contextlib.suppress(OSError):
            asr_wav.unlink(missing_ok=True)
    return EpisodeRawAnalysis(
        asr_segments=asr_segments, scenes=scenes, audio=audio, warnings=warnings
    )
