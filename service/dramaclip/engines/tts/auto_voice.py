"""从剧集自动提取参考音色：主角台词最清晰的一段 → 抠音频 → 人声分离。

解决的摩擦：克隆引擎需要 3~10 秒参考音色，让用户自己去剧集里找一段干净的
很麻烦——而分析数据里连「谁在什么时候说了什么」都有。选**台词量最大的
主角**最清晰的 4~10 秒连续段，抽出人声、跑 MDX-Net 分离去 BGM。

挑选规则：
- 主角 = 台词字数最多的说话人（声纹聚类标签，同标签即同一人）；
- 连续段 4~10s 直接用，越接近 7s 越好（短了音色信息不足，长了混入他人插话）；
- 主角没有合适连续段时，取其最长段居中截 8s；
- 全都找不到（无转写/无说话人/段全过短）→ ValueError，调用方如实转达。
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dramaclip.engines.tts import reference_clean, vocal_separation
from dramaclip.infra.compute import ComputeReport
from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg

_MIN_S, _MAX_S, _TARGET_S = 4.0, 10.0, 8.0
_EXTRACT_AR = 24000

# 一次提取 = ffmpeg 抽段 + MDX 分离，全程秒级文件名落盘。并发出片批里多条
# 任务同时走到这里会互踩（同秒同名 raw、先洗完先删、MDX 模型并发加载），
# 所以整条提取管线串行；可重入——调用方可在锁内先查再调 extract_auto_voice。
_EXTRACT_LOCK = threading.RLock()


def extract_lock() -> threading.RLock:
    """提取串行锁：调用方要「锁内查最新音色、没有才提取」时用它包住整段。"""
    return _EXTRACT_LOCK


def _segments_of(analysis_row: dict[str, Any]) -> list[dict[str, Any]]:
    raw = analysis_row.get("asr_segments", "[]")
    try:
        segments = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return [s for s in segments if isinstance(s, dict) and s.get("text")]


def _lead_speaker(segments: list[dict[str, Any]]) -> str | None:
    """台词字数最多的说话人 = 主角；无说话人标签（旧分析）返回 None。"""
    totals: dict[str, int] = {}
    for seg in segments:
        speaker = seg.get("speaker")
        if not speaker:
            continue
        totals[str(speaker)] = totals.get(str(speaker), 0) + len(str(seg.get("text") or ""))
    return max(totals, key=lambda s: totals[s]) if totals else None


def _pick_span(segments: list[dict[str, Any]], speaker: str) -> tuple[float, float] | None:
    """主角的可用连续段：4~10s 直接取（越接近 7s 越好）；过长段居中截 _TARGET_S。"""
    own = [s for s in segments if s.get("speaker") == speaker]
    inline = [
        (float(s["start"]), float(s["end"]))
        for s in own
        if _MAX_S >= float(s["end"]) - float(s["start"]) >= _MIN_S
    ]
    if inline:
        return min(inline, key=lambda span: abs(span[1] - span[0] - 7.0))
    longs = [
        (float(s["start"]), float(s["end"]))
        for s in own
        if float(s["end"]) - float(s["start"]) > _MAX_S
    ]
    if longs:
        start, end = max(longs, key=lambda span: span[1] - span[0])
        mid = (start + end) / 2
        return (mid - _TARGET_S / 2, mid + _TARGET_S / 2)
    return None


def _speaker_totals(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    episodes: list[dict[str, Any]],
) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in episodes:
        record = analysis_by_id.get(str(row["id"]))
        if record is None:
            continue
        for seg in _segments_of(record):
            speaker = seg.get("speaker")
            if speaker:
                name = str(speaker)
                totals[name] = totals.get(name, 0) + len(str(seg.get("text") or ""))
    return totals


def rank_speakers(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    episodes: list[dict[str, Any]],
) -> list[str]:
    """跨集按台词字数从多到少排说话人；同字数按标签稳定排序。"""
    totals = _speaker_totals(analysis_by_id, episodes)
    return sorted(totals, key=lambda name: (-totals[name], name))


def pick_best_span_for(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    episodes: list[dict[str, Any]],
    speaker: str,
) -> tuple[dict[str, Any], float, float, str] | None:
    """为指定说话人挑最优参考段：跨集取时长最接近 7s 的连续段。"""
    best: tuple[float, dict[str, Any], float, float] | None = None
    for row in episodes:
        record = analysis_by_id.get(str(row["id"]))
        if record is None:
            continue
        span = _pick_span(_segments_of(record), speaker)
        if span is None:
            continue
        score = abs(span[1] - span[0] - 7.0)
        if best is None or score < best[0]:
            best = (score, row, span[0], span[1])
    if best is None:
        return None
    _, row, start, end = best
    return (row, start, end, speaker)


def pick_dual_spans(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    episodes: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], float, float, str]]:
    """为双人对谈挑两位不同说话人各自的参考段（台词量前两位、各有可用段）。

    段位不足或某人所有段都过短时跳过该人，取到下一位；一位都没有时返回空表。
    """
    picked: list[tuple[dict[str, Any], float, float, str]] = []
    for speaker in rank_speakers(analysis_by_id, episodes):
        span = pick_best_span_for(analysis_by_id, episodes, speaker)
        if span is None:
            continue
        picked.append(span)
        if len(picked) == 2:
            break
    return picked


def pick_best_span(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    episodes: list[dict[str, Any]],
) -> tuple[dict[str, Any], float, float, str] | None:
    """在给定集行里选最优：(集行, start, end, 主角)。时长越接近 7s 越优。

    分析记录由调用方按集 id 读好递进来（2026-11-28 解耦：引擎不 import repos）。"""
    best: tuple[float, dict[str, Any], float, float, str] | None = None
    for row in episodes:
        record = analysis_by_id.get(str(row["id"]))
        if record is None:
            continue
        segments = _segments_of(record)
        speaker = _lead_speaker(segments)
        if speaker is None:
            continue
        span = _pick_span(segments, speaker)
        if span is None:
            continue
        score = abs(span[1] - span[0] - 7.0)
        if best is None or score < best[0]:
            best = (score, row, span[0], span[1], speaker)
    if best is None:
        return None
    _, row, start, end, speaker = best
    return (row, start, end, speaker)


def extract_auto_voice(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    data_dir: Path,
    episodes: list[dict[str, Any]],
    *,
    speaker: str | None = None,
) -> dict[str, Any]:
    """主入口：选段 → ffmpeg 抽音频 → 人声分离 → 落盘。返回给前端展示/直接采用。

    指定 ``speaker`` 时只取该说话人的参考段，供双人对谈为 A/B 各备一把嗓子。
    """
    with _EXTRACT_LOCK:
        return _extract_locked(analysis_by_id, data_dir, episodes, speaker=speaker)


def _extract_locked(
    analysis_by_id: Mapping[str, dict[str, Any] | None],
    data_dir: Path,
    episodes: list[dict[str, Any]],
    *,
    speaker: str | None = None,
) -> dict[str, Any]:
    picked = (
        pick_best_span_for(analysis_by_id, episodes, speaker)
        if speaker
        else pick_best_span(analysis_by_id, episodes)
    )
    if picked is None:
        if speaker:
            raise ValueError(
                f"说话人「{speaker}」没有可用的参考段：需要 4 秒以上的连续台词"
            )
        raise ValueError(
            "剧集中没有可用的参考段：需要先完成剧集分析（带说话人），"
            "且主角有 4 秒以上的连续台词"
        )
    row, start, end, speaker = picked
    source = Path(str(row["source_path"]))
    if not source.is_file():
        raise ValueError(f"源文件不在盘上：{source}")

    voices_dir = data_dir / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    raw_path = voices_dir / f"auto-raw-{stamp}.wav"
    subprocess.run(
        [
            resolve_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(source),
            "-vn", "-ac", "1", "-ar", str(_EXTRACT_AR), str(raw_path),
        ],
        capture_output=True, timeout=120, check=True,
    )

    models_dir = data_dir / "models"
    # 分离设备恒 auto：tts.device 只承诺 torch 那条栈（规格 §3.5）。worker 的 auto
    # 路径自带「CUDA 试跑失败→整段 CPU 重跑并写明原因」，所以降级链是
    # CUDA 分离 → CPU 分离 → 滤镜，滤镜只留给 CPU 分离也失败的情况。
    compute: ComputeReport | None = None
    clean_reason = ""
    try:
        separated = vocal_separation.clean_reference(models_dir, raw_path, device="auto")
        final, compute, cleaned_with = separated.path, separated.compute, "separation"
    except Exception as exc:  # noqa: BLE001 - CPU 分离也失败才落到滤镜
        # 回退本身允许，但必须说破：调用方要能区分「分离完成」与「滤镜凑合」。
        final = reference_clean.clean_reference(raw_path)
        cleaned_with = "filter"
        clean_reason = f"{type(exc).__name__}: {exc}"
        compute = reference_clean.filter_report(
            f"人声分离不可用（{clean_reason}），已用 ffmpeg 滤镜链清洗"
        )
    raw_path.unlink(missing_ok=True)

    final_name = voices_dir / f"auto-ref-{stamp}.wav"
    final.rename(final_name)
    return {
        "path": str(final_name),
        "speaker": speaker,
        "start": round(start, 2),
        "end": round(end, 2),
        "seconds": round(end - start, 1),
        "cleaned_with": cleaned_with,
        "compute": compute.to_dict() if compute is not None else None,
        "clean_reason": clean_reason,
    }
