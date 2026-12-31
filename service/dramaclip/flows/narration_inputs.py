"""规划原料装配：项目真名映射、逐集转写输入与 OCR 人物称呼候选。"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.analysis import hotwords as hotwords_engine
from dramaclip.engines.analysis.speaker_identity import (
    alias_map_of,
    canonical_mapping,
    speaker_name_of,
)
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration.plan_inputs import (
    scene_cuts_of,
    scored_windows_of,
    visual_frames_of,
)
from dramaclip.infra import config
from dramaclip.infra.storage.repos import analysis as analysis_repo

SPEAKER_MAPPING_SETTINGS_KEY = config.SPEAKER_MAPPING_KEY
CHARACTER_ALIASES_SETTINGS_KEY = config.CHARACTER_ALIASES_KEY


def _json_object(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def character_aliases_of(settings: dict[str, Any]) -> dict[str, str]:
    return alias_map_of(_json_object(settings.get(CHARACTER_ALIASES_SETTINGS_KEY)))


def speaker_mapping_of(settings: dict[str, Any]) -> dict[str, str]:
    """真名映射，并按全局角色别名/称谓收敛值；坏 JSON 一律空表。"""
    parsed = _json_object(settings.get(SPEAKER_MAPPING_SETTINGS_KEY))
    mapping = {
        str(key).strip(): str(value).strip()
        for key, value in parsed.items()
        if str(key).strip() and str(value).strip()
    }
    return canonical_mapping(mapping, character_aliases_of(settings))


def apply_speaker_mapping(
    segments: list[Any], mapping: dict[str, str] | None, *, episode_number: int | None = None
) -> list[Any]:
    """真名映射应用：先查带集号键，再回落裸标签；空映射原列表直通。"""
    if not mapping:
        return segments
    out: list[Any] = []
    for seg in segments:
        speaker = str(getattr(seg, "speaker", "") or "").strip()
        name = speaker_name_of(mapping, episode_number, speaker) if speaker else None
        if name is not None:
            seg = seg.model_copy(update={"speaker": name})
        out.append(seg)
    return out


def _ocr_input_segments(record: dict[str, Any]) -> list[dict[str, Any]]:
    """ASR 未完成时把硬字幕作为无说话人原料；speaker 留空，不伪造角色 ID。"""
    raw = record.get("ocr_segments")
    if not raw:
        return []
    try:
        items = json.loads(str(raw))
    except (TypeError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    segments: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item["start"])
            end = float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        text = str(item.get("text") or "").strip()
        if text and end > start:
            segments.append({"start": start, "end": end, "text": text, "speaker": ""})
    segments.sort(key=lambda seg: seg["start"])
    return segments


def collect_episode_inputs(
    context: AppContext,
    episodes: list[dict[str, Any]],
    speaker_mapping: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """收集可用于剧情理解的台词输入，按集号升序；ASR 优先，OCR 草稿兜底。"""
    inputs: list[dict[str, Any]] = []
    for episode in sorted(episodes, key=lambda ep: int(ep["episode_number"])):
        record = analysis_repo.get(context.conn, str(episode["id"]))
        if record is None:
            continue
        asr_segments = apply_speaker_mapping(
            narration_pipeline.parse_asr_segments(record["asr_segments"]),
            speaker_mapping,
            # 带集号键（自动映射全是这种）不带集号就永远查不到：剧本链路曾因此
            # 只有人工建的裸标签生效，人物识别结果进不了剧本。
            episode_number=int(episode["episode_number"]),
        )
        if asr_segments:
            dialogue_source = "asr"
            segments = [
                {
                    "start": seg.start,
                    "end": seg.end,
                    "text": seg.text,
                    "speaker": seg.speaker,
                }
                for seg in asr_segments
            ]
        else:
            dialogue_source = "ocr"
            segments = _ocr_input_segments(record)
        if not segments:
            continue
        inputs.append(
            {
                "number": int(episode["episode_number"]),
                "episode_id": str(episode["id"]),
                "duration": float(episode.get("duration") or 0.0),
                "dialogue_source": dialogue_source,
                "cast": hotwords_engine.cast_terms([seg["text"] for seg in segments]),
                "segments": segments,
                "scene_cuts": scene_cuts_of(record.get("scene_data")),
                "visual_track": visual_frames_of(record.get("visual_track")),
                "conflict_scores": scored_windows_of(record.get("conflict_scores")),
                "highlights": scored_windows_of(record.get("highlights")),
            }
        )
    return inputs


def cast_hints_of_project(context: AppContext, episodes: list[dict[str, Any]]) -> str:
    """全剧 OCR 字幕条 → 人物表候选称呼；没有 OCR 就空串。"""
    from dramaclip.engines.analysis import hotwords as hotwords_engine
    from dramaclip.engines.analysis.models import OcrSegment

    bars: list[Any] = []
    for episode in episodes:
        record = analysis_repo.get(context.conn, str(episode["id"]))
        raw = (record or {}).get("ocr_segments")
        if not raw:
            continue
        try:
            items = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and str(item.get("text") or "").strip():
                try:
                    bars.append(OcrSegment.model_validate(item))
                except Exception:  # noqa: BLE001 - 单条形状不对就跳过
                    continue
    return "、".join(hotwords_engine.cast_hints(bars))
