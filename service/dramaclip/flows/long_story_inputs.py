"""长剧情窗口取数（flows 层）：从分析记录读出集画像、悬念尾劲与窗口线名。

引擎 long_story.py 只保留纯窗口函数；DB 读取归 flows，数据以参数递给引擎。
"""

from __future__ import annotations

import json
import re
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.models import StoryBeat, Storyline
from dramaclip.engines.narration.plan_inputs import parse_conflicts
from dramaclip.infra.storage.repos import analysis as analysis_repo


def _asr_segments(raw_json: Any) -> list[AsrSegment]:
    """分析记录里的 asr_segments JSON → 台词表（坏 JSON 由调用方兜底）。"""
    return [AsrSegment.model_validate(item) for item in json.loads(str(raw_json))]


def episode_profile(
    context: AppContext, episode_inputs: list[dict[str, Any]]
) -> dict[int, tuple[int, bool]]:
    """集号 → (该集最高冲突分, 是否可编排)。

    可编排 = 有分析记录 + 有冲突场景 + 有台词。缺任一项的集放进窗口就是一段
    「画面在动但没人说话」的黑洞，长剧情最受不了这个。
    """
    profile: dict[int, tuple[int, bool]] = {}
    for episode in episode_inputs:
        number = int(episode["number"])
        record = analysis_repo.get(context.conn, str(episode["episode_id"]))
        if record is None:
            profile[number] = (0, False)
            continue
        try:
            conflicts = parse_conflicts(record["conflict_scores"])
            peak = max((scene.score for scene in conflicts), default=0)
            usable = bool(conflicts) and bool(_asr_segments(record["asr_segments"]))
        except Exception:  # noqa: BLE001 - 坏记录=这一集不可编排，不挡别的窗口
            profile[number] = (0, False)
            continue
        profile[number] = (peak, usable)
    return profile


def episode_suspense(
    context: AppContext, episode_inputs: list[dict[str, Any]]
) -> dict[int, float]:
    """集号 → 悬念尾劲（0~100）：最后一拍冲突越靠集尾越强、台词收在问/叹/省略，越像停在钩子上。"""
    out: dict[int, float] = {}
    for episode in episode_inputs:
        number = int(episode["number"])
        record = analysis_repo.get(context.conn, str(episode["episode_id"]))
        if record is None:
            out[number] = 0.0
            continue
        try:
            conflicts = parse_conflicts(record["conflict_scores"])
            asr = _asr_segments(record["asr_segments"])
        except Exception:  # noqa: BLE001 - 坏记录=悬念分 0，不挡窗口选择
            out[number] = 0.0
            continue
        if not conflicts:
            out[number] = 0.0
            continue
        last = max(conflicts, key=lambda scene: scene.end)
        duration = max(
            float(episode.get("duration") or 0.0),
            max(scene.end for scene in conflicts),
        )
        tail_ratio = last.end / duration if duration > 0 else 0.0
        tail_text = str(asr[-1].text or "").strip() if asr else ""
        hook_tail = 1.0 if tail_text.endswith(("？", "?", "！", "!", "…", "...")) else 0.0
        out[number] = float(last.score) * (0.5 + 0.5 * tail_ratio) + 10.0 * hook_tail
    return out


def window_hook(
    context: AppContext, episode_inputs: list[dict[str, Any]], span: list[int]
) -> str:
    """窗口的故事线名（≤12 字）：取窗口里冲突峰最高那一场的 reason。"""
    by_number = {int(ep["number"]): str(ep["episode_id"]) for ep in episode_inputs}
    best: tuple[int, str] = (0, "")
    for episode in span:
        episode_id = by_number.get(episode)
        if episode_id is None:
            continue
        record = analysis_repo.get(context.conn, episode_id)
        if record is None:
            continue
        try:
            conflicts = parse_conflicts(record["conflict_scores"])
        except Exception:  # noqa: BLE001
            conflicts = []
        for scene in conflicts:
            reason = str(getattr(scene, "reason", "") or "").strip()
            if reason and scene.score > best[0]:
                best = (scene.score, reason)
    return re.sub(r"[\s，。！？、：；…“”‘’（）()·,.:;!?\"']+", "", best[1])[:12]


def _candidate_beat(raw: Any) -> StoryBeat | None:
    if not isinstance(raw, dict):
        return None
    episode_raw = raw.get("episode")
    if episode_raw is None:
        return None
    try:
        episode = int(episode_raw)
    except (TypeError, ValueError):
        return None
    return StoryBeat(episode=episode, quote=str(raw.get("quote") or ""))


def _candidate_storyline(item: dict[str, Any]) -> Storyline | None:
    beats = [
        beat
        for beat in (_candidate_beat(raw) for raw in item.get("beats") or [])
        if beat is not None
    ]
    climax = _candidate_beat(item.get("climax"))
    ending = _candidate_beat(item.get("ending"))
    if not beats and climax is None and ending is None:
        return None
    return Storyline(beats=beats, climax=climax, ending=ending)


def storyline_for_span(
    candidates: list[dict[str, Any]] | None,
    span: list[int],
    blocked: set[str] | None = None,
) -> Storyline | None:
    """从项目故事线候选里挑一条覆盖窗口全部集号的线，供长剧情先定弧后选场。"""
    wanted = {int(number) for number in span}
    blocked_names = set(blocked or ())
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or "") in blocked_names:
            continue
        storyline = _candidate_storyline(item)
        if storyline is None:
            continue
        covered = {
            int(beat.episode)
            for beat in [*storyline.beats, storyline.climax, storyline.ending]
            if beat is not None
        }
        if wanted <= covered:
            beats = [beat for beat in storyline.beats if int(beat.episode) in wanted]
            climax = (
                storyline.climax
                if storyline.climax is not None and int(storyline.climax.episode) in wanted
                else None
            )
            ending = (
                storyline.ending
                if storyline.ending is not None and int(storyline.ending.episode) in wanted
                else (beats[-1] if beats else None)
            )
            return Storyline(beats=beats, climax=climax, ending=ending)
    return None
