"""转写精修作业体：抽音频、第二通道识别、字符对齐替换并写回。"""

from __future__ import annotations

import contextlib
import json
import threading
from pathlib import Path

from dramaclip.api.context import AppContext
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.infra.storage.repos import analysis as analysis_repo


def run_refine(
    context: AppContext,
    job_id: str,
    episode_id: str,
    source: Path,
    runtime: Path,
    model_dir: Path,
    cancel: threading.Event,
) -> str:
    """作业体：抽音频 → 第二通道识别 → 字符对齐替换 → 写回。"""
    from dramaclip.engines.analysis import pipeline as analysis_pipeline
    from dramaclip.engines.analysis.asr.nano_gguf import NanoGgufEngine
    from dramaclip.engines.analysis.refine import align_replace

    record = analysis_repo.get(context.conn, episode_id)
    if record is None:
        raise RuntimeError("转写结果已不在，精修中止")
    segments = [
        AsrSegment(**item)
        for item in _loads_list(record["asr_segments"])
        if isinstance(item, dict)
    ]
    if not segments:
        raise RuntimeError("该集转写为空，无可精修内容")

    wav = context.work_dir / f"refine-{episode_id}.wav"
    try:
        context.job_store.set_progress(job_id, 10.0, "提取音频")
        analysis_pipeline.extract_audio(source, wav, cancel)
        if cancel.is_set():
            raise RuntimeError("已取消")
        context.job_store.set_progress(job_id, 30.0, "第二通道识别")
        engine = NanoGgufEngine(runtime, model_dir)
        hypothesis = "".join(seg.text for seg in engine.transcribe(wav))
        if cancel.is_set():
            raise RuntimeError("已取消")
        context.job_store.set_progress(job_id, 80.0, "对齐替换")
        refined, stats = align_replace(segments, hypothesis)
        changed = sum(
            1 for old, new in zip(segments, refined, strict=False) if old.text != new.text
        )
        analysis_repo.update_asr_segments(
            context.conn,
            episode_id,
            json.dumps([seg.model_dump() for seg in refined], ensure_ascii=False),
        )
        context.job_store.set_progress(job_id, 100.0, "完成")
        return (
            f"精修完成：对齐 {stats.aligned:.0%}，替换 {stats.replaced} 段，"
            f"实际变化 {changed} 段"
        )
    finally:
        with contextlib.suppress(OSError):
            wav.unlink(missing_ok=True)


def _loads_list(raw: object) -> list[object]:
    if not raw:
        return []
    try:
        value = json.loads(str(raw))
    except (TypeError, json.JSONDecodeError, ValueError):
        return []
    return value if isinstance(value, list) else []
