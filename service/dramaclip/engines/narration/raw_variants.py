"""纯原片出片模板卡的形态变体（M1b）：跨集高光混剪 / 金句大字。

本模块只做纯计算，不 import modes（避免与编排器循环依赖）：
- 能力判定：模板 params / promo_tasks → 是否允许 BGM、是否烧字幕、形态 flavor；
- 跨集选窗：线内候选按冲突分选，同时守住「覆盖 ≥2 集、单集时长 ≤60%」；
- 标签与金句回链：逐段填说话人/情绪，金句卡把最强台词写进 subtitle_text；
- 软缺陷：金句回链/标签缺失、跨集覆盖不足或单集独大，交给编排层落 defects。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import (
    EpisodeScene,
    MaterialByEpisode,
    episode_order,
    strongest_line,
)
from dramaclip.engines.narration.findings import Finding, ReviewReport
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.engines.narration.rule_registry import finding_severity as _FS
from dramaclip.engines.subtitle.emotion_matcher import match_emotion

# 与 modes 的软时长容差/跨集罚分同口径（不从 modes import，避免循环依赖）。
_OVERSHOOT = 1.25
_UNDERSHOOT = 0.75
_CROSS_PENALTY = 8.0
_MAX_EPISODE_SHARE = 0.60

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def truthy(value: object) -> bool:
    """设置值真值判定：bool 原样；字符串只认 1/true/yes/on（大小写不敏感）。"""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in _TRUTHY


def allows_bgm(params: Any) -> bool:
    """模板是否允许给纯原片成片铺 BGM 床（export.bgm）。"""
    return truthy((params or {}).get("export.bgm"))


def allows_subtitle(params: Any) -> bool:
    """模板是否要给纯原片成片烧字幕（subtitle.burn 或指定预设）。"""
    data = params or {}
    if truthy(data.get("subtitle.burn")):
        return True
    return bool(str(data.get("subtitle.default_preset") or "").strip())


def flavor_of(params: Any, promo_tasks: Any) -> str | None:
    """模板形态标记：climax 预设 → 金句大字；其余带留存/BGM/字幕 → 高光混剪。"""
    data = params or {}
    if str(data.get("subtitle.default_preset") or "").strip() == "climax":
        return "quote_card"
    if "retain" in (promo_tasks or ()) or allows_bgm(data) or allows_subtitle(data):
        return "highlight_mix"
    return None


def _scene_key(scene: EpisodeScene) -> tuple[str, float, float]:
    return (scene.episode_id, round(float(scene.start), 3), round(float(scene.end), 3))


def retain_pool(
    candidates: list[EpisodeScene], anchor_episode_ids: set[str]
) -> list[EpisodeScene]:
    """二创回顾候选池：故事线跨 ≥2 集且锚定集有 ≥3 窗时只收锚定集，否则全量。"""
    pool = list(candidates)
    anchored = [scene for scene in pool if scene.episode_id in anchor_episode_ids]
    if len(anchor_episode_ids) >= 2 and len(anchored) >= 3:
        return anchored
    return pool


def _duration(scene: EpisodeScene | TimelineSegment) -> float:
    return float(scene.end - scene.start)


def _episode_durations(
    selected: Sequence[EpisodeScene | TimelineSegment],
) -> dict[str, float]:
    durations: dict[str, float] = {}
    for scene in selected:
        durations[scene.episode_id] = durations.get(scene.episode_id, 0.0) + _duration(scene)
    return durations


def _greedy_select(
    pool: list[EpisodeScene], target: float, source_mode: str
) -> list[EpisodeScene]:
    """与 modes._select_duration_budget 同款贪心：软目标只选整窗，不截断。"""
    remaining = list(pool)
    selected: list[EpisodeScene] = []
    selected_duration = 0.0
    episode_counts: dict[str, int] = {}
    while remaining:
        if selected and selected_duration >= target:
            break
        best_index = 0
        best_rank: tuple[float, float] | None = None
        near_soft_limit = selected_duration >= target * _UNDERSHOOT
        for index, scene in enumerate(remaining):
            duration = _duration(scene)
            score = float(scene.score)
            if source_mode == "cross":
                score -= episode_counts.get(scene.episode_id, 0) * _CROSS_PENALTY
            if near_soft_limit and selected_duration + duration > target * _OVERSHOOT:
                score -= 1000.0
            rank = (score, duration)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_index = index
        scene = remaining.pop(best_index)
        selected.append(scene)
        selected_duration += _duration(scene)
        episode_counts[scene.episode_id] = episode_counts.get(scene.episode_id, 0) + 1
    return selected


def _rebalance_cross_episode(
    pool: list[EpisodeScene], selected: list[EpisodeScene]
) -> list[EpisodeScene]:
    """跨集再平衡：单集时补别集；某集时长占比超 60% 时先补别集，补不到就丢主导集低分窗。"""
    if len({scene.episode_id for scene in pool}) < 2:
        return selected
    dropped: set[tuple[str, float, float]] = set()
    for _ in range(len(pool) * 2 + 4):
        if not selected:
            break
        total = sum(_duration(scene) for scene in selected)
        if total <= 0:
            break
        durations = _episode_durations(selected)
        selected_keys = {_scene_key(scene) for scene in selected}
        available = [
            scene
            for scene in pool
            if _scene_key(scene) not in selected_keys and _scene_key(scene) not in dropped
        ]
        only = next(iter(durations)) if len(durations) == 1 else None
        if only is not None:
            additions = [scene for scene in available if scene.episode_id != only]
            if not additions:
                break
            selected.append(max(additions, key=lambda s: (float(s.score), episode_order(s))))
            continue
        dominant, top_duration = max(durations.items(), key=lambda item: item[1])
        if top_duration / total <= _MAX_EPISODE_SHARE + 1e-9:
            break
        additions = [scene for scene in available if scene.episode_id != dominant]
        if additions:
            selected.append(max(additions, key=lambda s: (float(s.score), episode_order(s))))
            continue
        dominant_scenes = [scene for scene in selected if scene.episode_id == dominant]
        if len(dominant_scenes) <= 1:
            break
        victim = min(dominant_scenes, key=lambda s: (float(s.score), episode_order(s)))
        selected.remove(victim)
        dropped.add(_scene_key(victim))
    return selected


def select_cross_episode_windows(
    windows: list[EpisodeScene],
    target_duration_s: int | float | None,
    source_mode: str = "auto",
) -> list[EpisodeScene]:
    """模板变体的跨集选窗：软预算贪心 + 覆盖 ≥2 集/单集 ≤60% 再平衡。

    target 为空/非正或候选总长未超软上限时全量入池；输出按冲突分降序、同时序。
    """
    deduped: dict[tuple[str, float, float], EpisodeScene] = {}
    for scene in windows:
        deduped.setdefault(_scene_key(scene), scene)
    pool = list(deduped.values())
    if not pool:
        return []
    target = float(target_duration_s) if target_duration_s and target_duration_s > 0 else 0.0
    total = sum(_duration(scene) for scene in pool)
    if target <= 0 or total <= target * _OVERSHOOT:
        selected = list(pool)
    else:
        selected = _greedy_select(pool, target, source_mode)
    selected = _rebalance_cross_episode(pool, selected)
    return sorted(selected, key=lambda scene: (-float(scene.score), episode_order(scene)))


def _match_window_line(
    segments: list[AsrSegment], span: tuple[float, float] | None, start: float, end: float
) -> AsrSegment | None:
    if span is not None:
        for segment in segments:
            if segment.start == span[0] and segment.end == span[1]:
                return segment
    return next((seg for seg in segments if seg.end > start and seg.start < end), None)


def _annotate_segment(
    segment: TimelineSegment, entry: Any, flavor: str
) -> TimelineSegment:
    if entry is None or not entry.asr:
        return segment.model_copy(
            update={
                "speaker_label": segment.speaker_label or "主角",
                "emotion_label": segment.emotion_label or match_emotion("", None),
            }
        )
    scene = EpisodeScene(
        number=int(entry.number),
        episode_id=segment.episode_id,
        scene_index=0,
        start=segment.start,
        end=segment.end,
        score=0,
    )
    quote, span = strongest_line(scene, entry.asr)
    matched = _match_window_line(entry.asr, span, segment.start, segment.end)
    quote_text = str(quote or "").strip()
    matched_text = str(matched.text or "").strip() if matched is not None else ""
    speaker = str((matched.speaker if matched is not None else "") or "").strip() or "主角"
    emotion = match_emotion(
        quote_text or matched_text,
        matched.emotion if matched is not None else None,
    )
    update: dict[str, Any] = {
        "speaker_label": segment.speaker_label or speaker,
        "emotion_label": segment.emotion_label or emotion,
    }
    if flavor == "quote_card":
        update["subtitle_text"] = quote_text or segment.subtitle_text
    return segment.model_copy(update=update)


def annotate_segments(
    plan: PlanData, material: MaterialByEpisode | None, flavor: str | None
) -> PlanData:
    """给模板变体逐段填说话人/情绪标签；金句卡另写最强台词进 subtitle_text。"""
    if not flavor:
        return plan
    updated: list[TimelineSegment] = []
    for segment in plan.timeline:
        entry = material.get(segment.episode_id) if material else None
        updated.append(_annotate_segment(segment, entry, flavor))
    return plan.model_copy(update={"timeline": updated})


def _window_texts(material: MaterialByEpisode | None, segment: TimelineSegment) -> set[str] | None:
    if material is None:
        return None
    entry = material.get(segment.episode_id)
    if entry is None:
        return None
    return {
        str(seg.text or "").strip()
        for seg in entry.asr
        if seg.end > segment.start and seg.start < segment.end and str(seg.text or "").strip()
    }


def quote_card_defects(plan: PlanData, material: MaterialByEpisode | None) -> list[dict[str, Any]]:
    """金句卡 L1 软检：每段金句逐字出自该段台词、人物/情绪标签齐全。"""
    findings: list[Finding] = []
    for index, segment in enumerate(plan.timeline):
        text = str(segment.subtitle_text or "").strip()
        allowed = _window_texts(material, segment)
        grounded = bool(text) and (allowed is None or text in allowed)
        if not grounded:
            findings.append(
                Finding(
                    rule_id="RAW_QUOTE_NOT_GROUNDED",
                    layer="structure",
                    severity=_FS("RAW_QUOTE_NOT_GROUNDED"),
                    passed=False,
                    message=(
                        f"金句段字幕「{text[:16] or '（空）'}」不在该段台词转写里"
                        "（金句必须逐字取自原声）"
                    ),
                    location=f"timeline[{index}]",
                    needs_human=True,
                    fix_hint="把该段换成窗口内真实说出的一句台词，或重选冲突窗",
                )
            )
        label_ok = bool(str(segment.speaker_label or "").strip()) and bool(
            str(segment.emotion_label or "").strip()
        )
        if not label_ok:
            findings.append(
                Finding(
                    rule_id="RAW_QUOTE_LABEL_MISSING",
                    layer="structure",
                    severity=_FS("RAW_QUOTE_LABEL_MISSING"),
                    passed=False,
                    message="金句段缺少人物/情绪标签（大字卡必须让观众一眼看清谁在什么情绪下说的）",
                    location=f"timeline[{index}]",
                    needs_human=True,
                    fix_hint="补齐说话人与情绪标签后重出",
                )
            )
    return ReviewReport(target="mode", findings=findings).defect_rows()


def cross_episode_defects(plan: PlanData) -> list[dict[str, Any]]:
    """高光混剪 L1 软检：覆盖 ≥2 集，且单集时长占比 ≤60%。"""
    durations = _episode_durations(list(plan.timeline))
    total = sum(durations.values())
    if not durations or total <= 0:
        return []
    findings: list[Finding] = []
    if len(durations) < 2:
        findings.append(
            Finding(
                rule_id="RAW_HIGHLIGHT_SINGLE_EPISODE",
                layer="structure",
                severity=_FS("RAW_HIGHLIGHT_SINGLE_EPISODE"),
                passed=False,
                message="跨集高光混剪只覆盖了 1 集：至少要点到 2 集才成立",
                location="timeline",
                needs_human=True,
                fix_hint="扩大故事线或候选集，补入别集名场面",
            )
        )
    else:
        dominant, top_duration = max(durations.items(), key=lambda item: item[1])
        share = top_duration / total
        if share > _MAX_EPISODE_SHARE + 1e-9:
            findings.append(
                Finding(
                    rule_id="RAW_HIGHLIGHT_EPISODE_DOMINANT",
                    layer="structure",
                    severity=_FS("RAW_HIGHLIGHT_EPISODE_DOMINANT"),
                    passed=False,
                    message=(
                        f"跨集高光混剪中 {dominant[:8]} 集占时长 {share:.0%}，超过 60% 上限"
                    ),
                    location="timeline",
                    needs_human=True,
                    fix_hint="换成别集名场面，减少单集取材占比",
                )
            )
    return ReviewReport(target="mode", findings=findings).defect_rows()


def finish_variant(plan: PlanData, material: MaterialByEpisode | None, strategy: Any) -> PlanData:
    """编排出口统一收口：模板变体填标签/金句并追加软缺陷；无 flavor 原样返回。"""
    flavor = getattr(getattr(strategy, "raw", None), "variant_flavor", None)
    if not flavor or not plan.timeline:
        return plan
    annotated = annotate_segments(plan, material, flavor)
    if flavor == "quote_card":
        rows = quote_card_defects(annotated, material)
    elif flavor == "highlight_mix":
        rows = cross_episode_defects(annotated)
    else:
        rows = []
    if not rows:
        return annotated
    return annotated.model_copy(update={"defects": [*annotated.defects, *rows]})
