"""analysis 单集执行族：第一层分析、OCR 融合、视觉轨、精炼与语义收口。

从 `flows/analysis_job.py` 抽出（P3 第二刀）。本模块只负责“一集怎么跑完”，
批次编排、全剧 OCR/热词挖掘、失败回收仍留在 `analysis_job.py`。测试打桩入口
在本模块；`analysis_job` 仅保留 `_analyze_one` 兼容导出给作业编排与直调测试。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines import llm_trace
from dramaclip.engines.analysis import (
    contact_sheet,
    fusion,
    llm_refine,
    pipeline,
    subtitle_ocr,
)
from dramaclip.engines.analysis.models import (
    AsrSegment,
    AudioFeatures,
    EpisodeRawAnalysis,
    OcrSegment,
    SceneInfo,
)
from dramaclip.engines.semantic import pipeline as semantic_pipeline
from dramaclip.engines.semantic.models import SemanticResult
from dramaclip.engines.vision import runtime as vision_engine
from dramaclip.engines.vision_telemetry import vision_batch
from dramaclip.flows.analysis_signatures import (
    _current_signature,
    _raw_matches,
    _vision_stale,
    _vision_stamp,
)
from dramaclip.infra import compute_budget, config, metrics
from dramaclip.infra.cloud_errors import classify_cloud_error
from dramaclip.infra.stage_clock import StageClock
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _jsonable(value: Any) -> Any:
    """json.dumps(default=…) 的 numpy 兜底：标量 .item() 转 python 原生类型。

    分析链路里混进 numpy 值的口子不止一个（rapidocr 框坐标、funasr 时间戳、
    librosa 特征……且随引擎版本漂移）——任何一层漏转，落库 json.dumps 就是
    「Object of type float32 is not JSON serializable」（真机 2026-10-20 十集连挂）。
    鸭子类型取 .item()，不 import numpy（非 ml 环境也能导入本模块）。
    """
    item = getattr(value, "item", None)
    if callable(item) and not isinstance(value, (str, bytes)):
        try:
            return item()
        except Exception:  # noqa: BLE001 - .item() 语义不合就按不可序列化报
            pass
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _dumps(payload: Any) -> str:
    return json.dumps(payload, default=_jsonable)


def _project_name_of(context: AppContext, episode: dict[str, Any]) -> str:
    """项目名（精炼提示词的语境）；取不到用占位。"""
    project = projects_repo.get(context.conn, str(episode["project_id"]))
    return str(project["name"]) if project else "这部剧"


def _contact_sheet(context: AppContext, episode: dict[str, Any]) -> str | None:
    """生成逐集 contact sheet（视觉轨输入与预览资产），返回落库路径；失败仅留痕。

    分档语义：拼图是增强品不是必需品——ffmpeg 失败/时长缺失只记 warn 落 NULL，
    分析照常完成，消费端对 NULL 回退纯台词行为（同 subtitle_band 的 NULL 口径）。
    """
    try:
        out = context.data_dir / "contact_sheets" / f"{episode['id']}.png"
        contact_sheet.build_contact_sheet(
            Path(str(episode["source_path"])),
            out,
            duration_s=float(episode["duration"] or 0.0),
        )
        return str(out)
    except Exception as exc:
        context.notifier.log(
            "warn",
            f"第{episode['episode_number']}集 拼图生成失败（不影响分析）: {exc}",
        )
        return None


def _describe_frames(
    context: AppContext,
    vision: vision_engine.VisionSession | vision_engine.CloudVisionSession | None,
    episode: dict[str, Any],
    episode_id: str,
    report: Callable[[float, str], None],
    cancel: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """视觉轨逐图描述（P2b）：按画面理解档位采样 → 4 张一组多图请求 → 编号回填解析。

    会话由任务级持有（模型跨集复用）；会话建不起来时这里静默返回 []——原因在
    任务级 ``analysis_job`` 开任务时已 warn 一次（含缺哪件文件），不在此逐集重复。
    档位=off（``vision.quality``）同样静默返回 []，任务级开话前已 info 一次。
    单集内的失败才在这里 warn。
    """
    if vision is None:
        return []
    spec = vision_engine.quality_spec(context.settings)
    if spec is None:
        return []
    engine_kind = (
        "cloud" if isinstance(vision, vision_engine.CloudVisionSession) else "local"
    )
    started = time.perf_counter()
    try:
        # 批次桶由 runtime 公共流程在全部组成功后发布；失败/取消不产出半成品指标。
        with vision_batch() as vision_stats:
            frames = vision.describe_episode(
                Path(str(episode["source_path"])),
                float(episode["duration"] or 0.0),
                context.work_dir / episode_id / "vl",
                count=spec[0],
                frame_width=spec[1],
                on_progress=lambda frac, text: report(round(frac, 3), text),
                cancel=cancel,
            )
        if vision_stats:
            metrics.record(
                context.data_dir,
                "vision_batch",
                engine_kind=engine_kind,
                **vision_stats,
            )
        return frames
    except Exception as exc:
        # 取消不是云端失败；其余异常在既有“降级为空画面轨”之外补一条结构化画像，
        # 错误只记类别/状态码，warn 文案与返回 [] 的行为保持不变。
        if not getattr(exc, "cancelled", False):
            error_kind, http_status = classify_cloud_error(exc)
            failure: dict[str, object] = {
                "engine_kind": engine_kind,
                "wall_s": round(max(0.0, time.perf_counter() - started), 3),
                "error_kind": error_kind,
            }
            if http_status is not None:
                failure["http_status"] = http_status
            metrics.record(context.data_dir, "vision_batch_failed", **failure)
        context.notifier.log(
            "warn",
            f"第{episode['episode_number']}集 画面理解失败（不影响分析）: {exc}",
        )
        return []


def _rerun_visual_track(
    context: AppContext,
    vision: vision_engine.VisionSession | vision_engine.CloudVisionSession | None,
    episode: dict[str, Any],
    episode_id: str,
    report: Callable[[float, str], None],
    cancel: threading.Event | None,
    clock: StageClock,
) -> None:
    """画面理解档位变更的续跑补跑：转写不陪跑，按新档位重采 frames 换掉旧画面轨。

    源没变，contact_sheet 拼图仍可信——从旧轨里保留，只换 frames 与 engine 标记。
    """
    label = f"第{episode['episode_number']}集"
    context.notifier.log(
        "info", f"{label} 画面理解档位变更：按新档位补跑画面理解"
    )
    with clock.stage("画面理解"):
        frames = _describe_frames(context, vision, episode, episode_id, report, cancel)
    old_track: dict[str, Any] = {}
    stored_track = analysis_repo.get_visual_track(context.conn, episode_id)
    if stored_track:
        try:
            parsed = json.loads(stored_track)
            if isinstance(parsed, dict):
                old_track = parsed
        except json.JSONDecodeError:
            pass
    track: dict[str, Any] = dict(old_track)
    if frames:
        track["frames"] = frames
        track["engine"] = vision.model_id if vision is not None else ""
    analysis_repo.update_visual_track(
        context.conn, episode_id, _dumps(track) if track else None
    )


def _stored_vision_stamp(episode: dict[str, Any]) -> str:
    parts = str(episode.get("source_signature") or "").split("|")
    return parts[2] if len(parts) >= 3 else ""


def _vision_cache_matches(
    context: AppContext, episode: dict[str, Any], raw_signature: str | None
) -> bool:
    """已有画面轨是否可在 ASR/文本重跑时复用。

    必须同时证明：源段未变、库存签名含画面 stamp、该 stamp 与当前采样规格和模型
    身份完全一致。旧两段式签名无法证明模型身份，保守返回 False，只多跑一次 VL。
    """
    if not _raw_matches(episode, raw_signature):
        return False
    current = _vision_stamp(context.settings)
    if current == "off":
        return False
    return _stored_vision_stamp(episode) == current


def _reusable_visual_track(
    context: AppContext,
    episode: dict[str, Any],
    episode_id: str,
    raw_signature: str | None,
    clock: StageClock,
) -> dict[str, Any] | None:
    """读取可复用视觉轨；frames 缺失/损坏/配置失配时返回 None 走重算。"""
    if not _vision_cache_matches(context, episode, raw_signature):
        return None
    stored_track = analysis_repo.get_visual_track(context.conn, episode_id)
    if not stored_track:
        return None
    try:
        track = json.loads(stored_track)
    except json.JSONDecodeError:
        return None
    if not isinstance(track, dict):
        return None
    frames = track.get("frames")
    if not isinstance(frames, list) or not frames:
        return None

    sheet = track.get("contact_sheet")
    if sheet and not Path(str(sheet)).is_file():
        # 拼图只是便宜的预览/抽帧资产；文件被清理时单独补图，不连带请求 VL。
        with clock.stage("拼图"):
            regenerated = _contact_sheet(context, episode)
        if regenerated:
            track["contact_sheet"] = regenerated
        else:
            track.pop("contact_sheet", None)
    return track


def _cached_media_arguments(
    context: AppContext, episode: dict[str, Any], raw_signature: str | None
) -> tuple[dict[str, Any], list[str]]:
    """构造 pipeline 的场景/音频缓存入参，并返回命中的阶段名。"""
    cached = _cached_media_features(context, episode, raw_signature)
    if cached is None:
        return {}, []
    scenes, audio = cached
    return (
        {"cached_scenes": scenes, "cached_audio": audio},
        ["场景检测", "音频特征"],
    )


def _resolve_visual_track(
    context: AppContext,
    vision: vision_engine.VisionSession | vision_engine.CloudVisionSession | None,
    episode: dict[str, Any],
    episode_id: str,
    raw_signature: str | None,
    job_id: str,
    report: Callable[[float, str], None],
    cancel_event: threading.Event,
    clock: StageClock,
) -> tuple[dict[str, Any], bool]:
    """命中视觉缓存则直接返回；否则抽拼图并请求视觉模型生成新轨。"""
    reusable = _reusable_visual_track(
        context, episode, episode_id, raw_signature, clock
    )
    if reusable is not None:
        context.notifier.log(
            "info",
            f"第{episode['episode_number']}集 画面配置未变："
            "复用已有画面理解结果，不重复请求视觉模型",
            job_id=job_id,
        )
        return reusable, True

    track: dict[str, Any] = {}
    with clock.stage("拼图"):
        sheet = _contact_sheet(context, episode)
    with clock.stage("画面理解"):
        frames = _describe_frames(
            context, vision, episode, episode_id, report, cancel_event
        )
    if sheet is not None:
        track["contact_sheet"] = sheet
    if frames:
        track["frames"] = frames
        track["engine"] = vision.model_id if vision is not None else ""
    return track, False


def _parse_first_layer(
    record: dict[str, Any], *, require_asr: bool = True
) -> EpisodeRawAnalysis | None:
    try:
        asr_raw = record["asr_segments"] if require_asr else record.get("asr_segments")
        asr_segments = [
            AsrSegment.model_validate(item) for item in json.loads(asr_raw or "[]")
        ]
        # OCR 挖掘阶段会用字符串 "[]" 预占 NOT NULL 的 ASR 列；必须按解析后的句段
        # 判空，不能把非空 JSON 文本误当成“已有转写”，否则会跳过 ASR 并把空语义标完成。
        if require_asr and not asr_segments:
            return None
        return EpisodeRawAnalysis(
            asr_segments=asr_segments,
            scenes=[
                SceneInfo.model_validate(item)
                for item in json.loads(record["scene_data"] or "[]")
            ],
            audio=AudioFeatures.model_validate(
                json.loads(record["audio_features"] or "{}")
            ),
        )
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _cached_media_features(
    context: AppContext, episode: dict[str, Any], raw_signature: str | None
) -> tuple[list[SceneInfo], AudioFeatures] | None:
    """源未变时复用场景/音频特征；它们与 ASR 模型、热词和说话人重算无关。"""
    if not _raw_matches(episode, raw_signature):
        return None
    record = analysis_repo.get(context.conn, str(episode["id"]))
    if record is None:
        return None
    # OCR-first 预写行的场景/音频列是 NULL；不能让 Pydantic 默认值把“没跑过”
    # 伪装成“跑过且为空”。真实音频分析必有能量曲线点。
    if not record.get("scene_data") or not record.get("audio_features"):
        return None
    parsed = _parse_first_layer(record, require_asr=False)
    if parsed is None or not parsed.audio.energy_curve:
        return None
    return parsed.scenes, parsed.audio


def _resumable_raw(
    context: AppContext,
    episode: dict[str, Any],
    raw_signature: str | None,
    *,
    strict: bool = False,
) -> EpisodeRawAnalysis | None:
    """上轮残留可续跑时，从库里重建第一层产物；不可续返回 None。

    判据两条同时成立：源签名（不含语义 stamp）相同——第一层产物属于源，不属于
    语义配置，换 LLM 后照样可续；第一层产物能完整解析（半截/损坏按不可续走全量
    重算）。语义列在此之后总会被重跑覆盖：空（上轮死在语义层）按当前配置补跑，
    有值且 stamp 失配（换配置重析）按新配置覆盖。

    ``strict``（显式选集=用户点名「重新分析本集」）：已 done 的集一律不可续。
    改热词、换 ASR 模型都不进源签名，用户让新配置生效靠的就是这个入口——放宽
    判据只服务隐式全量路径（源没变、只是换了语义配置），不许蔓延到点名重析。
    """
    if not _raw_matches(episode, raw_signature):
        return None
    if strict and episode.get("status") == "done":
        return None
    record = analysis_repo.get(context.conn, str(episode["id"]))
    if record is None:
        return None
    return _parse_first_layer(record, require_asr=True)


def _extract_bars(
    context: AppContext,
    episode: dict[str, Any],
    cancel: threading.Event | None = None,
) -> tuple[
    list[OcrSegment] | None,
    tuple[float, float] | None,
    list[tuple[float, float]] | None,
]:
    """单集 OCR 抽取，返回 (字幕条, 源带, 行框)；失败返回 None 并留痕（不阻塞分析主链路）。

    字幕带与逐行框随字幕条一起回传（覆盖数据链）：调用方落库
    episode_analysis.subtitle_band，编码端 delogo 逐行擦除、烧录字幕带内压位。
    """
    duration = float(episode["duration"] or 0)
    if duration <= 0:
        return None, None, None
    try:
        return subtitle_ocr.extract_subtitles(
            Path(str(episode["source_path"])),
            context.work_dir / f"ocr_{episode['id']}",
            duration_s=duration,
            cancel=cancel,
            max_frames=config.get_int(context.settings, "analysis.ocr_max_frames"),
            max_chars=config.get_int(context.settings, "analysis.ocr_max_chars"),
            device=str(context.settings.get("analysis.ocr_device", "auto")),
            workers=compute_budget.ocr_workers(
                context.settings.get("analysis.ocr_workers")
            ),
        )
    except ImportError:
        return None, None, None  # rapidocr 未安装：ml extras 约定的纯 ASR 路径
    except Exception as exc:  # noqa: BLE001 - OCR 失败不影响分析主链路
        if (cancel is not None and cancel.is_set()) or bool(getattr(exc, "cancelled", False)):
            raise
        context.notifier.log("warn", f"OCR 字幕通道失败（不影响分析）: {exc}")
        return None, None, None


def _fuse_ocr(
    context: AppContext,
    episode: dict[str, Any],
    asr: list[AsrSegment],
    ocr_bars: list[OcrSegment] | None = None,
    ocr_band: tuple[float, float] | None = None,
    ocr_lines: list[tuple[float, float]] | None = None,
    cancel: threading.Event | None = None,
) -> tuple[
    list[AsrSegment],
    list[OcrSegment] | None,
    tuple[float, float] | None,
    list[tuple[float, float]] | None,
]:
    """硬字幕 OCR 通道 + 融合（analysis.ocr_enabled 默认开）。

    第三元是探测到的源字幕带、第四元是逐行框（覆盖数据链）：即便没融合出字幕条
    也要回传落库——带的位置是源片属性，与本轮台词抽取成败无关。
    """
    if context.settings.get("analysis.ocr_enabled", "1") != "1":
        return asr, None, ocr_band, ocr_lines
    if ocr_bars is None:
        extracted = _extract_bars(context, episode, cancel=cancel)
        if extracted is None:
            return asr, None, ocr_band, ocr_lines
        ocr_bars, ocr_band, ocr_lines = extracted
    if not ocr_bars:
        return asr, None, ocr_band, ocr_lines
    return fusion.fuse(asr, ocr_bars, cancel=cancel), ocr_bars, ocr_band, ocr_lines


def _reentry_signature(
    context: AppContext, episode: dict[str, Any]
) -> tuple[str | None, str | None, tuple[str, str] | None]:
    """重入判据三件套：(组合签名=存储值, 其源段, 该集的重入留痕)。

    签名在**分析开始前**取：产物对应的是这份源；分析中途源被换则存的仍是旧
    签名，下轮判定必然失配重算——宁多算一轮，不把新签名盖在旧源产物上。
    语义 stamp 只管语义列的失效（换模型/改语义提示词 → 语义按新配置重跑），
    不参与源失效：转写/OCR/场景等贵步骤跟着源走，不跟语义配置陪跑。
    """
    signature = _current_signature(context, episode)
    raw_part = signature.split("|", 1)[0] if signature else None
    raw_matches = _raw_matches(episode, raw_part)
    semantic_stale = raw_matches and episode.get("source_signature") != signature
    notice = _stale_notice(episode, raw_matches, semantic_stale, signature=signature)
    return signature, raw_part, notice


def _stale_notice(
    episode: dict[str, Any],
    raw_matches: bool,
    semantic_stale: bool,
    *,
    signature: str | None,
) -> tuple[str, str] | None:
    """重入留痕（仅 done 集且签名可取）：源变了是警告（全量重算），只换语义
    配置是知情（第一层保留、语义按新配置重跑）。"""
    if episode["status"] != "done" or signature is None:
        return None
    if not raw_matches:
        return ("warn", "源已变更，重新分析")
    if semantic_stale:
        return ("info", "语义配置已变更：转写/OCR/场景保留，按新配置重跑语义层")
    return None


def _semantic_stats(
    result: SemanticResult,
    *,
    wall_s: float,
    usage: dict[str, Any],
    failures: dict[str, str] | None = None,
) -> dict[str, object]:
    """语义批次可聚合标量：墙钟、成功 LLM 往返/token、产出规模、降级分类。

    不含文本与题材自由字串；``conflict_error``/``genre_error`` 只放稳定错误类
    （成功或未配置为空串）。失败重试的 HTTP 往返不在 llm_trace 用量内（只累计
    成功响应）；这里的 llm_calls 是成功返回的调用轮数。
    """
    failures = failures or {}
    return {
        "wall_s": round(max(0.0, float(wall_s)), 3),
        "llm_calls": int(usage.get("calls") or 0),
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
        "usage_estimated": bool(usage.get("estimated")),
        "conflicts": len(result.conflict_scores),
        "highlights": len(result.highlights),
        "genre_present": bool(result.genre),
        "conflict_error": str(failures.get("conflict", "")),
        "genre_error": str(failures.get("genre", "")),
    }


def _run_semantic(
    raw: EpisodeRawAnalysis, context: AppContext, job_id: str, episode_id: str
) -> SemanticResult:
    """语义层带业务头留痕：集号/任务归属进 trace，用量才追得到具体一集。"""
    started = time.perf_counter()
    with llm_trace.trace_context(
        stage="analysis", job_id=job_id, episode_id=episode_id
    ):
        result = semantic_pipeline.enhance(
            raw,
            context.settings,
            trace_dir=llm_trace_dir(context),
            trace_tag=episode_id,
        )
        # 用量与失败分类在 trace_context 退出时重置，必须在块内取副本。
        usage = llm_trace.current_usage()
        failures = llm_trace.current_failures()
    wall_s = time.perf_counter() - started
    metrics.record(
        context.data_dir,
        "semantic_batch",
        **_semantic_stats(
            result, wall_s=wall_s, usage=usage, failures=failures
        ),
    )
    return result


def _record_episode_metrics(
    context: AppContext,
    index: int,
    total: int,
    stored: EpisodeRawAnalysis | None,
    clock: StageClock,
    *,
    error: Exception | None = None,
    reused_stages: list[str] | None = None,
) -> None:
    """落一条单集指标：成功/失败共用字段，失败只多异常类名，不带异常正文。"""
    event = "analysis_episode_failed" if error is not None else "analysis_episode"
    fields: dict[str, Any] = {
        "job_type": "analysis",
        "episode_index": index,
        "total": total,
        "resumed": stored is not None,
        "duration_s": round(clock.top_level_seconds, 3),
        "stages": metrics.span_totals(clock.spans),
        "top_level_stages": metrics.span_totals(clock.top_level_spans),
        "reused_stages": sorted(set(reused_stages or [])),
    }
    if error is not None:
        fields["error_class"] = type(error).__name__
    metrics.record(context.data_dir, event, **fields)


def _asr_stats_sink(data_dir: Path) -> Callable[[dict[str, object]], None]:
    """ASR 批次指标回调：落一条 ``asr_transcribe``；写盘失败由 metrics 自行吞掉。"""

    def _record(stats: dict[str, object]) -> None:
        metrics.record(data_dir, "asr_transcribe", **stats)

    return _record


def _asr_failure_sink(data_dir: Path) -> Callable[[dict[str, object]], None]:
    """ASR 失败画像回调：落独立的 ``asr_transcribe_failed``，不混进成功事件。"""

    def _record(stats: dict[str, object]) -> None:
        metrics.record(data_dir, "asr_transcribe_failed", **stats)

    return _record


def _refine_stats(
    outcome: llm_refine.RefineOutcome | None,
    *,
    wall_s: float,
    segments_in: int,
    circuit_open: bool = False,
) -> dict[str, object]:
    """把转写精炼结果抽成可聚合标量；不含台词文本与异常正文。

    熔断跳过（circuit_open，未发起调用）与引擎自身的未配置/坏数据/失败分开，
    便于区分“端点不行”和“连续失败后本任务主动止损”。
    """
    if circuit_open or outcome is None:
        return {
            "outcome": "circuit_open",
            "wall_s": round(max(0.0, float(wall_s)), 3),
            "segments": int(segments_in),
            "attempts": 0,
            "guard_repairs": 0,
            "error_class": "",
        }
    reason = outcome.reason or ("applied" if outcome.applied else "failed")
    return {
        "outcome": reason,
        "wall_s": round(max(0.0, float(wall_s)), 3),
        "segments": int(segments_in),
        "attempts": int(getattr(outcome, "attempts", 0) or 0),
        "guard_repairs": int(getattr(outcome, "guard_repairs", 0) or 0),
        "error_class": str(getattr(outcome, "error_class", "") or ""),
    }


def _run_refine_stage(
    context: AppContext,
    clock: StageClock,
    *,
    asr_segments: list[AsrSegment],
    ocr_segments: list[OcrSegment] | None,
    project_name: str,
    hotwords: str,
    tripped: bool,
) -> llm_refine.RefineOutcome | None:
    """跑“转写精炼”阶段并落一条 ``llm_refine``；熔断时不调 LLM，只记跳过。

    精炼引擎内部已把所有 LLM/护栏失败转成 applied=False 回退，不抛异常；
    指标写盘失败由 metrics 自行吞掉，均不影响分析主流程。
    """
    started = time.perf_counter()
    if tripped:
        outcome: llm_refine.RefineOutcome | None = None
    else:
        with clock.stage("转写精炼"):
            outcome = llm_refine.refine_segments(
                asr_segments,
                ocr_segments=ocr_segments,
                project_name=project_name,
                hotwords=hotwords,
                settings=context.settings,
            )
    wall_s = time.perf_counter() - started
    metrics.record(
        context.data_dir,
        "llm_refine",
        **_refine_stats(
            outcome,
            wall_s=wall_s,
            segments_in=len(asr_segments),
            circuit_open=tripped,
        ),
    )
    return outcome




# 两段写入的取舍：第一层（转写/场景/音频/OCR）跑完立即落库、语义列显式清空，
# 语义层完成**才**标 done——最贵的转写不被最易挂的 LLM 连坐。重入判据见
def _refine_and_persist_asr(
    context: AppContext,
    clock: StageClock,
    *,
    asr_segments: list[AsrSegment],
    ocr_segments: list[OcrSegment] | None,
    episode: dict[str, Any],
    label: str,
    job_id: str,
    hotwords: str,
    refine_state: dict[str, int | bool] | None,
) -> list[AsrSegment]:
    """运行转写精炼、更新熔断状态，并把采纳结果回写 ASR 列。"""
    tripped = bool(refine_state.get("tripped")) if refine_state else False
    refine_outcome = _run_refine_stage(
        context,
        clock,
        asr_segments=asr_segments,
        ocr_segments=ocr_segments,
        project_name=_project_name_of(context, episode),
        hotwords=hotwords,
        tripped=tripped,
    )
    if refine_outcome is not None and refine_state is not None:
        failed = not refine_outcome.applied and "attempt" in refine_outcome.detail
        refine_state["failures"] = (
            int(refine_state.get("failures", 0)) + 1 if failed else 0
        )
        if refine_state["failures"] >= 2 and not refine_state.get("tripped"):
            refine_state["tripped"] = True
            context.notifier.log(
                "warning",
                "转写精炼连续失败，本任务后续集跳过精炼（产物为融合分段）；"
                "端点恢复后重跑分析即可补上",
                job_id=job_id,
            )
    if refine_outcome is not None and refine_outcome.applied:
        asr_segments = refine_outcome.segments
        # 上面的 upsert 存的是融合分段；只改内存会让 narration/auto_voice 读到旧文本。
        # 崩在两次写之间不丢数据：重入判据看语义列，补跑吃库里这份融合段。
        analysis_repo.update_asr_segments(
            context.conn,
            str(episode["id"]),
            _dumps([seg.model_dump() for seg in asr_segments]),
        )
        context.notifier.log(
            "info",
            f"{label} 转写精炼：{len(asr_segments)} 句（{refine_outcome.detail}）",
            job_id=job_id,
        )
    elif refine_outcome is not None and refine_outcome.detail not in ("LLM 未配置",):
        context.notifier.log(
            "warn",
            f"{label} 转写精炼未生效（{refine_outcome.detail}）；产物为融合分段",
            job_id=job_id,
        )
    return asr_segments


# `_resumable_raw`：隐式全量路径源没变就沿用第一层；点名重析一律重转写。
def _analyze_one(
    context: AppContext,
    job_id: str,
    episode: dict[str, Any],
    index: int,
    total: int,
    language: str,
    cancel_event: threading.Event,
    *,
    vision: vision_engine.VisionSession | vision_engine.CloudVisionSession | None = None,
    refine_state: dict[str, int | bool] | None = None,
    ocr_bars: list[OcrSegment] | None = None, ocr_band: tuple[float, float] | None = None,
    ocr_lines: list[tuple[float, float]] | None = None,
    hotwords: str = "",
    resume_strict: bool = False,
    separate_vocals: bool = False,
) -> bool:
    """分析单集；返回是否成功（失败标记后继续其余集）。取舍见上方注释。"""
    episode_id = str(episode["id"])
    label = f"第{episode['episode_number']}集"
    clock = StageClock()
    reused_stages: list[str] = []
    # 单调钳制：转写管线报完「分析完成 100%」后视觉轨还会续报——不钳会 100%→48% 回跳
    peak = [float("-inf")]

    def report(percent: float, message: str) -> None:
        overall = max(30 + (index + percent) / total * 70, peak[0])
        peak[0] = overall
        context.job_store.set_progress(job_id, round(overall, 1), f"{label} {message}")
        context.notifier.progress(job_id, round(overall, 1), f"{label} {message}")

    # 分析开始前取签名（理由见 _reentry_signature）：中途源被换则存旧签名，
    # 下轮判定必然失配重算——宁多算一轮，不把新签名盖在旧源产物上。
    signature, raw_part, notice = _reentry_signature(context, episode)
    if notice is not None:
        level, message = notice
        context.notifier.log(level, f"{label} {message}", job_id=job_id)
    episodes_repo.set_status(context.conn, episode_id, "analyzing")
    stored: EpisodeRawAnalysis | None = None
    try:
        stored = _resumable_raw(context, episode, raw_part, strict=resume_strict)
        if stored is not None:
            if notice is None:  # 语义配置变更的重入在上面已留痕，这里只报「续跑」
                msg = f"{label} 上轮语义层未完成：沿用转写结果，直接补语义"
                context.notifier.log("info", msg, job_id=job_id)
            raw = stored
            if _vision_stale(context, episode):
                _rerun_visual_track(
                    context, vision, episode, episode_id, report, cancel_event, clock
                )
        else:
            media_kwargs, media_reused = _cached_media_arguments(
                context, episode, raw_part
            )
            reused_stages.extend(media_reused)
            transcriber = context.analysis_runtime.transcriber()
            with clock.stage("转写/场景/音频"):
                raw = pipeline.analyze_episode(
                    video_path=Path(str(episode["source_path"])),
                    work_dir=context.work_dir / episode_id,
                    transcriber=transcriber,
                    language=language,
                    cancel=cancel_event,
                    report=report,
                    hotwords=hotwords,
                    separate_vocals=separate_vocals,
                    stats_sink=_asr_stats_sink(context.data_dir),
                    stage_sink=clock.record,
                    failure_sink=_asr_failure_sink(context.data_dir),
                    **media_kwargs,
                )
            # 算力账落任务行：通知流会滚走，任务详情才是可复核的真相源。
            compute_report = getattr(transcriber, "compute", lambda: None)()
            if compute_report is not None:
                context.job_store.set_compute(job_id, [compute_report.to_dict()])
            # 转写质量预警（时间轴坍缩特征等）：如实转达不拦流程——分析层没有更好的
            # 时间轴可换，能做的是把「这份转写不可信」告诉用户，建议切云端重析。
            for warning in raw.warnings:
                context.notifier.log("warn", f"{label} {warning}", job_id=job_id)
            with clock.stage("字幕OCR融合"):
                asr_segments, ocr_segments, band, band_lines = _fuse_ocr(
                    context, episode, raw.asr_segments, ocr_bars, ocr_band, ocr_lines,
                    cancel=cancel_event,
                )  # noqa: F841 - band_lines 落库见下方 subtitle_band
            ocr_json = _dumps([o.model_dump() for o in ocr_segments]) if ocr_segments else None
            track, visual_reused = _resolve_visual_track(
                context,
                vision,
                episode,
                episode_id,
                raw_part,
                job_id,
                report,
                cancel_event,
                clock,
            )
            if visual_reused:
                reused_stages.append("画面理解")
            # 视觉轨回执并入算力账：会话拉起后才有证据，转写与画面理解各记一条
            vision_report = vision.compute() if vision is not None else None
            if vision_report is not None:
                context.job_store.set_compute(
                    job_id, [r.to_dict() for r in (compute_report, vision_report) if r is not None]
                )
            analysis_repo.upsert(
                context.conn,
                episode_id,
                asr_segments=_dumps([seg.model_dump() for seg in asr_segments]),
                scene_data=_dumps([scene.model_dump() for scene in raw.scenes]),
                audio_features=raw.audio.model_dump_json(),
                ocr_segments=ocr_json,
                visual_track=_dumps(track) if track else None,
                # 覆盖数据链落库：{"band": [t,b], "lines": [[t,b],...]}（旧库为纯 list，
                # 读取端两种都认）。NULL=无硬字幕带/未探测/OCR 未装，消费端回退现状
                subtitle_band=(
                    _dumps(
                        {"band": [band[0], band[1]], "lines": band_lines or []}
                        if band is not None
                        else None
                    )
                    if band is not None
                    else None
                ),
                # 语义列显式清空（upsert 传 None 即置 NULL）：此后任何时刻挂掉，
                # 重入判据都能识别「这份源的第一层已就绪，只欠语义」。
            )
            if signature is not None:
                episodes_repo.set_source_signature(context.conn, episode_id, signature)
            asr_segments = _refine_and_persist_asr(
                context,
                clock,
                asr_segments=asr_segments,
                ocr_segments=ocr_segments or [],
                episode=episode,
                label=label,
                job_id=job_id,
                hotwords=hotwords,
                refine_state=refine_state,
            )
            # 语义层必须吃库里那一份：`raw` 携带的是融合前的原生分段，而重入路径
            # `_resumable_raw` 从库里重建——两份并存时，同一集会因「上轮有没有死在
            # 语义层」跑出不同的高光/冲突打分。
            raw = raw.model_copy(update={"asr_segments": asr_segments})
        with clock.stage("语义层"):
            semantic_result = _run_semantic(raw, context, job_id, episode_id)
        analysis_repo.update_semantic(
            context.conn,
            episode_id,
            conflict_scores=_dumps([s.model_dump() for s in semantic_result.conflict_scores]),
            highlights=_dumps([h.model_dump() for h in semantic_result.highlights]),
            genre=semantic_result.genre or None,
        )
        if signature is not None:
            # 语义跑完 stamp 同步翻新：不翻新则下一轮永远判语义失配。
            episodes_repo.set_source_signature(context.conn, episode_id, signature)
        if clock.spans:
            context.notifier.log("info", f"{label} 阶段耗时：{clock.summary()}", job_id=job_id)
        episodes_repo.mark_done(context.conn, episode_id)
        _record_episode_metrics(
            context, index, total, stored, clock, reused_stages=reused_stages
        )
        return True
    except Exception as exc:
        _record_episode_metrics(
            context,
            index,
            total,
            stored,
            clock,
            error=exc,
            reused_stages=reused_stages,
        )
        if cancel_event.is_set():
            # 用户取消（ffmpeg/管线抛出的取消异常也走这里）：集恢复进任务前的
            # 状态，job 由循环头的 mark_cancelled 收口——把取消记成「分析失败」
            # 是对用户的误报。
            episodes_repo.set_status(context.conn, episode_id, str(episode["status"]))
            context.notifier.log("info", f"{label} 已取消", job_id=job_id)
        else:
            episodes_repo.set_status(context.conn, episode_id, "failed")
            # 失败原因落任务行（append_detail 聚合）：状态轮询与日志流都会滚走，
            # 任务详情是事后唯一的可查账面——否则就是客户看到的「分析失败」三个字。
            context.job_store.append_detail(job_id, f"{label}: {exc}")
            context.notifier.log("error", f"{label} 分析失败: {exc}")
        return False
