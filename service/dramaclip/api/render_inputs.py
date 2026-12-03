"""导出渲染输入装配：ExportRun、画布尺寸、逐段旁白/词界、源路径与成片对照边车。

从 `api/export_render.py` 抽出（P3 第三刀第一段）。本模块只回答“渲染前需要
哪些输入、从哪里读”，不碰 FFmpeg 参数、字幕样式与编码策略；渲染编排仍在
`export_render.py`，RPC 外壳在 `export.py`。
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.export_audit import _note_degraded
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.subtitle.narration_lines import narration_lines
from dramaclip.infra import config
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo


@dataclass(frozen=True)
class ExportRun:
    """一次导出渲染的不变输入（export_id 之外全部只读，渲染期间不会改写）。"""

    export_id: str
    project_id: str
    plan_row: dict[str, Any]
    plan_data: PlanData
    cancel_event: threading.Event
    #: 渲染前阶段（自动音色提取/清洗）的算力回执：与 `video.encode` 并入同一条
    #: `export_jobs.compute` 数组，不另建任务行（规格 §3.5）。
    voice_reports: list[dict[str, Any]] = field(default_factory=list)


def tts_audio_by_segment(plan: PlanData) -> dict[int, str]:
    """段序号 → 旁白音频路径。按 segment.narration_id 显式取用，绝不按位置推断。"""
    by_id = {
        text.id: text.audio_path for text in plan.narration_texts if text.audio_path is not None
    }
    return {
        index: by_id[segment.narration_id]
        for index, segment in enumerate(plan.timeline)
        if segment.narration_id is not None and segment.narration_id in by_id
    }


def _output_size(settings: config.Settings) -> tuple[int, int]:
    """画布上限（不是成片尺寸——`resolve_canvas` 会按首集源画幅等比定，ADR-010）：
    读设置键 export.width/height（默认值源在 infra.config），偶数化并钳制最小 480。
    """
    width = max(config.get_int(settings, "export.width"), 480)
    height = max(config.get_int(settings, "export.height"), 480)
    return width - width % 2, height - height % 2


def _episode_paths_of(context: AppContext, plan_data: PlanData | None) -> dict[str, str]:
    """方案涉及集的源文件路径表（avsync 互相关的源侧抽取数据面）。"""
    if plan_data is None:
        return {}
    paths: dict[str, str] = {}
    for episode_id in sorted({str(seg.episode_id) for seg in plan_data.timeline}):
        row = episodes_repo.get(context.conn, episode_id)
        if row is not None and row.get("source_path"):
            paths[episode_id] = str(row["source_path"])
    return paths


def _narration_cues(plan_data: PlanData, segment_index: int) -> list[Any] | None:
    """这一段配音旁的词界 cue（.cues.json，edge stream 词界，与 synthesis 缓存同约定）。

    没有、读不出、形状不对都返回 None：调用方回退按字数比例分配。
    """
    if not (0 <= segment_index < len(plan_data.timeline)):
        return None
    slot = plan_data.timeline[segment_index].narration_id
    item = next((t for t in plan_data.narration_texts if t.id == slot), None) if slot else None
    if item is None or not item.audio_path:
        return None
    audio = Path(str(item.audio_path))
    cue_path = audio.with_name(audio.stem + ".cues.json")
    if not cue_path.is_file():
        return None
    try:
        cues = json.loads(cue_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return cues if isinstance(cues, list) else None


def _narration_lines(
    plan_data: PlanData, segment_index: int, text: str, cap: int, duration_s: float
) -> list[dict[str, Any]]:
    """解说字幕行：有词界 cue 走真实词时，没有就按字数比例；切行与最短停留同口径。"""
    in_range = 0 <= segment_index < len(plan_data.timeline)
    emotion = plan_data.timeline[segment_index].emotion_label if in_range else None
    cues = _narration_cues(plan_data, segment_index)
    return [
        {"start": line.start, "end": line.end, "text": line.text, "emotion_label": emotion}
        for line in narration_lines(text, cues, cap, duration_s)
    ]


def _write_film_map(
    context: AppContext,
    out_path: Path,
    film_map: list[dict[str, float | int | str]] | None,
) -> None:
    """成片↔源实测对照边车（.filmmap.json）：avsync/ending 自检的刻度来源。

    声明时间轴不含 jitter/保护区/atempo，互相关映射与词级出点检查吃它失真；
    渲染层实测对照落边车，重测（不再有内存里的 offsets）也能用同一刻度。
    量不到不落盘（旧片回退声明映射=旧行为）；成片删除移 .trash 时边车可能
    残留——只读产物，残留无害。
    """
    if not film_map:
        return
    try:
        out_path.with_suffix(".filmmap.json").write_text(
            json.dumps(film_map, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        _note_degraded(context, "成片对照边车", "自检将回退声明时间轴（精度降级）", exc)


def _load_film_map(out_path: Path) -> list[dict[str, float | int | str]] | None:
    sidecar = out_path.with_suffix(".filmmap.json")
    if not sidecar.is_file():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) and data else None


def _film_ending_of(
    context: AppContext,
    plan_data: PlanData | None,
    film_map: list[dict[str, float | int | str]] | None = None,
) -> tuple[float | None, list[tuple[float, float, str]] | None]:
    """成片最后一刀的源切点与该集台词句表（结尾出点检查的数据面）。

    取**最后一个原声段**：旁白/CTA 收尾不切源素材，词级出点对它无意义。
    film_map（批5）：有实测对照边车时出点用渲染层记录的 jitter 后安全窗
    终点——声明 end 与实际末刀差 ±0.3s+，词级判 mid_line 的精度被它吞掉。
    集无分析记录/无台词 → (None, None)，检查归灰。
    """
    if plan_data is None:
        return None, None
    originals = [seg for seg in plan_data.timeline if seg.audio == "original"]
    if not originals:
        return None, None
    last = originals[-1]
    ending_episode, ending_end = str(last.episode_id), float(last.end)
    if film_map:
        actual = [rec for rec in film_map if str(rec.get("audio")) == "original"]
        if actual:
            ending_episode = str(actual[-1].get("episode_id") or ending_episode)
            ending_end = float(actual[-1].get("source_end") or ending_end)
    record = analysis_repo.get(context.conn, ending_episode)
    if record is None:
        return None, None
    lines = [
        (float(a.start), float(a.end), str(a.text))
        for a in narration_pipeline.parse_asr_segments(str(record.get("asr_segments") or ""))
    ]
    return ending_end, lines or None
