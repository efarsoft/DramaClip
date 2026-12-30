"""候选段表（S4）：把「选哪几段画面」做成一张可编号的清单，交给编剧按号填词。

**为什么换掉旧契约**：旧链路是「模型先写一句解说 + 附一段引文 → 用 difflib 模糊匹配
把引文锚回时间轴 → `end = start + 估算时长`」。三个坑都在真机里出现过：
引文匹配不到就顺延挪集、估算时长和实测差半句、以及最终铺出来的窗口可能落在
集尾之外。候选段表把顺序倒过来：**先由编排层算出真实存在的段（带集号与起止），
模型只负责「第几号、说什么」**，时间轴直接用候选的真实起止，不再二次推算。

判据（方案 §5.1）：模型输出的每个候选号都对应真实存在的段；无「窗口 0.5s 装 37 字」。

阈值默认 60（业主 2026-12-09 拍板：70 太紧——全职妈妈只剩 11 段；50 太松——出现
57~76 秒长尾段），按项目可在 50~70 调。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import (
    EpisodeMaterial,
    EpisodeScene,
    MaterialByEpisode,
    has_dialogue,
    scene_visual_score,
)
from dramaclip.engines.narration.modes import _RAW_CLIP_VISUAL_W
from dramaclip.engines.narration.pace import char_budget

DEFAULT_MIN_SCORE = 60.0
DEFAULT_MAX_GAP_S = 1.5  # 同集邻接合并：间隙 ≤1.5s 视为连续剧情（与 raw_clip 同口径）
DEFAULT_MAX_SPAN_S = 30.0  # 单段上限：放宽到 30s，长对峙/连续动作不再被切碎
MIN_SCORE_FLOOR = 50.0
MIN_SCORE_CEIL = 70.0
_QUOTE_CHARS = 80  # 表格里每段的台词摘要长度：给足语境，又不塞满上下文

# 冲突分之外的补充候选（动作/静默入口）：候选表字段契约不变，只多给模型几段
# 真实可铺的画面。画面窗必须有画面轨样本背书；无画面轨时只收被台词夹住的停顿，
# 不拿集尾/集首未知画面凑数。
_VISUAL_MIN_WATCH = 7.0  # 高冲击画面帧准入线
_VISUAL_CHANGE_MIN_WATCH = 6.0  # 画面变化帧的放宽准入线
_SILENCE_MIN_S = 2.0  # 无对白停顿最短窗长（与哑段画布同口径）
_SILENCE_MIN_WATCH = 6.0  # 有画面轨时，静默窗的均分不得低于此线
_MAX_EXTRA_PER_EPISODE = 4  # 每集最多补几段，防止候选表被画面窗淹没


@dataclass(frozen=True)
class Candidate:
    """一个候选段：真实存在、可直接铺进时间轴的一段画面。

    `number` 是给模型引用的编号（1 起、按集号与时间单调递增），也是回读时的唯一凭据：
    模型只许引用这个号，铺轴只用这里的 `episode_id/start/end`。
    """

    number: int
    episode_id: str
    episode_number: int
    start: float
    end: float
    score: float
    scene_count: int
    quote: str = ""

    @property
    def duration_s(self) -> float:
        return round(self.end - self.start, 3)

    @property
    def max_chars(self) -> int:
        """这段画面装得下的口播字数上限（含标点），与门禁 estimate_duration 同源。

        0.2.7 实测稿里表只给时长不给字数，模型自己做除法——4.4s 的窗写了 28 字。
        把除法在这里做完，提示词和门禁就不会各算各的。
        """
        return char_budget(self.duration_s)


def min_score_from_settings(settings: dict[str, str] | None) -> float:
    """`narration.candidates.min_score`（默认 60，夹在 50~70）。

    夹紧而不是报错：阈值是手感参数，写错一位（600）不该让整条方案失败；夹到边界
    后行为可解释，且日志层能看出「被夹过」。
    """
    raw = (settings or {}).get("narration.candidates.min_score", "")
    try:
        value = float(raw) if str(raw).strip() else DEFAULT_MIN_SCORE
    except ValueError:
        return DEFAULT_MIN_SCORE
    return max(MIN_SCORE_FLOOR, min(MIN_SCORE_CEIL, value))


def _quote_of(material: MaterialByEpisode | None, episode_id: str, start: float, end: float) -> str:
    """段内台词摘要：按时间交集取最长一两句，截 `_QUOTE_CHARS`。

    没有台词（动作戏）就返回空串——空串是有效答案（模型据此知道「这段没词可引」），
    不是「没查到」。
    """
    if material is None:
        return ""
    episode = material.get(episode_id)
    if episode is None:
        return ""
    hits = [
        seg.text.strip()
        for seg in episode.asr
        if seg.text.strip() and seg.end > start and seg.start < end
    ]
    joined = " ".join(hits)
    return joined[:_QUOTE_CHARS]


def build_candidates(
    scenes: list[EpisodeScene],
    material: MaterialByEpisode | None = None,
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    max_gap_s: float = DEFAULT_MAX_GAP_S,
    max_span_s: float = DEFAULT_MAX_SPAN_S,
    require_dialogue: bool = False,
) -> list[Candidate]:
    """按「有效分门槛 + 同集邻接合并 + 单段上限」产出候选段表。

    * 有效分 = 冲突分 + 画面加成（与 raw_clip 同口径，无画面轨时加成恒 0）；
    * 只合并**同集**且间隙 ≤`max_gap_s` 的相邻场景，合并后长度不得超 `max_span_s`；
    * 输出按（集号, 起点）单调递增，编号从 1 起——模型引用号即定位，不依赖顺序推理。
    """
    kept: list[EpisodeScene] = [
        scene
        for scene in scenes
        if _effective_score(material, scene) >= min_score
        and (not require_dialogue or has_dialogue(material, scene))
    ]
    kept.sort(key=lambda s: (s.number, s.start))

    blocks: list[list[EpisodeScene]] = []
    for scene in kept:
        block = blocks[-1] if blocks else None
        if block is not None:
            last = block[-1]
            gap = scene.start - last.end
            span = scene.end - block[0].start
            if (
                scene.episode_id == last.episode_id
                and 0.0 <= gap <= max_gap_s
                and span <= max_span_s
            ):
                block.append(scene)
                continue
        blocks.append([scene])

    candidates: list[Candidate] = []
    for index, block in enumerate(blocks, start=1):
        first, last = block[0], block[-1]
        candidates.append(
            Candidate(
                number=index,
                episode_id=first.episode_id,
                episode_number=first.number,
                start=round(first.start, 2),
                end=round(last.end, 2),
                score=round(max(_effective_score(material, s) for s in block), 1),
                scene_count=len(block),
                quote=_quote_of(material, first.episode_id, first.start, last.end),
            )
        )
    return candidates


def _effective_score(material: MaterialByEpisode | None, scene: EpisodeScene) -> float:
    if material is None:
        return float(scene.score)
    return float(scene.score) + (scene_visual_score(material, scene) - 5.0) * _RAW_CLIP_VISUAL_W


def _frame_step(frames: list[dict[str, Any]], duration: float) -> float:
    """相邻画面帧的采样步长（中位数）；只有一帧时按集时长均分推断。"""
    ts = sorted(float(frame.get("t") or 0.0) for frame in frames)
    diffs = [b - a for a, b in zip(ts, ts[1:], strict=False) if b - a > 1e-6]
    if diffs:
        diffs.sort()
        return diffs[len(diffs) // 2]
    if duration > 0 and frames:
        return duration / len(frames)
    return 0.0


def _frame_cells(
    frames: list[dict[str, Any]], duration: float
) -> list[tuple[float, float, dict[str, Any], dict[str, Any] | None]]:
    """每一帧代表的采样格 [left, right]：相邻帧中点切界，首尾按半步外扩并夹在集内。"""
    ordered = sorted(frames, key=lambda frame: float(frame.get("t") or 0.0))
    step = _frame_step(ordered, duration)
    if step <= 0:
        return []
    cells: list[tuple[float, float, dict[str, Any], dict[str, Any] | None]] = []
    for index, frame in enumerate(ordered):
        t = float(frame.get("t") or 0.0)
        prev = ordered[index - 1] if index > 0 else None
        nxt = ordered[index + 1] if index + 1 < len(ordered) else None
        left = (float(prev.get("t") or 0.0) + t) / 2 if prev is not None else t - step / 2
        right = (t + float(nxt.get("t") or 0.0)) / 2 if nxt is not None else t + step / 2
        left = max(0.0, left)
        if duration > 0:
            right = min(duration, right)
        if right > left:
            cells.append((left, right, frame, prev))
    return cells


def _watch(frame: dict[str, Any]) -> float:
    try:
        return float(frame.get("watch_score") or 5.0)
    except (TypeError, ValueError):
        return 5.0


def _visual_changed(frame: dict[str, Any], prev: dict[str, Any] | None) -> bool:
    if prev is None:
        return False
    keys = ("scene", "shot", "people", "action")
    return any(
        str(frame.get(key) or "").strip() != str(prev.get(key) or "").strip() for key in keys
    )


def _notable_frame(frame: dict[str, Any], prev: dict[str, Any] | None) -> bool:
    watch = _watch(frame)
    return watch >= _VISUAL_MIN_WATCH or (
        _visual_changed(frame, prev) and watch >= _VISUAL_CHANGE_MIN_WATCH
    )


def _visual_score(min_score: float, avg_watch: float) -> float:
    """与 _effective_score 同源的画面加成：高冲击画面同样能跨过门槛。"""
    return round(min_score + (avg_watch - 5.0) * _RAW_CLIP_VISUAL_W, 1)


def _extra_candidate(
    material: MaterialByEpisode | None,
    *,
    number: int,
    episode_number: int,
    episode_id: str,
    start: float,
    end: float,
    score: float,
) -> Candidate:
    return Candidate(
        number=number,
        episode_id=episode_id,
        episode_number=episode_number,
        start=round(start, 2),
        end=round(end, 2),
        score=round(score, 1),
        scene_count=1,
        quote=_quote_of(material, episode_id, start, end),
    )


def _visual_change_extras(
    episode: dict[str, Any],
    material: MaterialByEpisode | None,
    *,
    min_score: float,
    max_span_s: float,
) -> list[Candidate]:
    """画面轨里 watch_score 高或画面发生明显变化的连续采样格 → 补充候选。"""
    frames = [f for f in (episode.get("visual_track") or []) if isinstance(f, dict)]
    if not frames:
        return []
    duration = float(episode.get("duration") or 0.0)
    cells = _frame_cells(frames, duration)
    if not cells:
        return []
    number = int(episode["number"])
    episode_id = str(episode.get("episode_id") or f"ep{number}")
    groups: list[list[tuple[float, float, dict[str, Any], dict[str, Any] | None]]] = []
    current: list[tuple[float, float, dict[str, Any], dict[str, Any] | None]] = []
    for cell in cells:
        if not _notable_frame(cell[2], cell[3]):
            if current:
                groups.append(current)
                current = []
            continue
        if current and cell[1] - current[0][0] > max_span_s:
            groups.append(current)
            current = []
        current.append(cell)
    if current:
        groups.append(current)

    extras: list[Candidate] = []
    for group in groups:
        start, end = group[0][0], group[-1][1]
        if end - start <= 0:
            continue
        avg_watch = sum(_watch(cell[2]) for cell in group) / len(group)
        extras.append(
            _extra_candidate(
                material,
                number=0,
                episode_number=number,
                episode_id=episode_id,
                start=start,
                end=end,
                score=_visual_score(min_score, avg_watch),
            )
        )
    return extras


def _dialogue_runs(episode: dict[str, Any]) -> list[tuple[float, float]]:
    """集内没有被台词覆盖的连续区间（升序）：[0, horizon] 减去台词并集。"""
    segments = []
    for seg in episode.get("segments") or []:
        try:
            start, end = float(seg["start"]), float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start and str(seg.get("text") or "").strip():
            segments.append((start, end))
    duration = float(episode.get("duration") or 0.0)
    frame_ts = [
        float(f.get("t") or 0.0) for f in (episode.get("visual_track") or []) if isinstance(f, dict)
    ]
    horizon = max([duration, *(end for _s, end in segments), *frame_ts, 0.0])
    if horizon <= 0:
        return []
    runs: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(segments):
        if start > cursor:
            runs.append((cursor, min(start, horizon)))
        cursor = max(cursor, end)
        if cursor >= horizon:
            break
    if cursor < horizon:
        runs.append((cursor, horizon))
    return [(start, end) for start, end in runs if end - start >= _SILENCE_MIN_S]


def _silence_extras(
    episode: dict[str, Any],
    material: MaterialByEpisode | None,
    *,
    min_score: float,
    max_span_s: float,
) -> list[Candidate]:
    """无对白停顿窗 → 补充候选：有画面轨须有画面帧且均分达标；无画面轨只收内部停顿。"""
    frames = [f for f in (episode.get("visual_track") or []) if isinstance(f, dict)]
    duration = float(episode.get("duration") or 0.0)
    frame_ts = [float(f.get("t") or 0.0) for f in frames]
    horizon = max([duration, *frame_ts, 0.0])
    number = int(episode["number"])
    episode_id = str(episode.get("episode_id") or f"ep{number}")
    extras: list[Candidate] = []
    for run_start, run_end in _dialogue_runs(episode):
        if not frames:
            # 无画面轨时不收集首/集尾未知画面，避免把片头片尾当动作戏选进片
            if not (run_start > 1e-6 and run_end < horizon - 1e-6):
                continue
            start, end, score = run_start, min(run_end, run_start + max_span_s), min_score
        else:
            inside = [
                frame
                for frame in frames
                if run_start - 1e-6 <= float(frame.get("t") or 0.0) <= run_end + 1e-6
            ]
            if not inside:
                continue
            avg_watch = sum(_watch(frame) for frame in inside) / len(inside)
            if avg_watch < _SILENCE_MIN_WATCH:
                continue
            start = run_start
            end = min(run_end, start + max_span_s)
            score = _visual_score(min_score, avg_watch)
        if end - start < _SILENCE_MIN_S:
            continue
        extras.append(
            _extra_candidate(
                material,
                number=0,
                episode_number=number,
                episode_id=episode_id,
                start=start,
                end=end,
                score=score,
            )
        )
    return extras


def _overlaps(candidate: Candidate, accepted: list[Candidate]) -> bool:
    return any(
        candidate.episode_id == other.episode_id
        and candidate.start < other.end - 1e-6
        and candidate.end > other.start + 1e-6
        for other in accepted
    )


def _merge_extras(
    base: list[Candidate], extras: list[Candidate], *, max_per_episode: int
) -> list[Candidate]:
    """补充候选去重叠、按集限流后并入基础表，再统一按（集号, 起点）重新编号。"""
    accepted: list[Candidate] = list(base)
    by_episode: dict[int, int] = {}
    ranked = sorted(extras, key=lambda item: (-item.score, item.episode_number, item.start))
    for extra in ranked:
        count = by_episode.get(extra.episode_number, 0)
        if count >= max_per_episode or _overlaps(extra, accepted):
            continue
        by_episode[extra.episode_number] = count + 1
        accepted.append(extra)
    ordered = sorted(accepted, key=lambda item: (item.episode_number, item.start, item.end))
    return [
        Candidate(
            number=index,
            episode_id=item.episode_id,
            episode_number=item.episode_number,
            start=item.start,
            end=item.end,
            score=item.score,
            scene_count=item.scene_count,
            quote=item.quote,
        )
        for index, item in enumerate(ordered, start=1)
    ]


def as_table(candidates: list[Candidate]) -> list[dict[str, Any]]:
    """给 LLM 的候选表（普通 dict，直接进 prompt / JSON 协议）。"""
    return [
        {
            "no": item.number,
            "episode": item.episode_number,
            "start": item.start,
            "end": item.end,
            "seconds": item.duration_s,
            "score": item.score,
            "quote": item.quote,
        }
        for item in candidates
    ]


def candidates_from_inputs(
    episode_inputs: list[dict[str, Any]],
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    max_gap_s: float = DEFAULT_MAX_GAP_S,
    max_span_s: float = DEFAULT_MAX_SPAN_S,
) -> list[Candidate]:
    """从编剧入参（`episode_inputs`）直接算候选表：冲突窗 + 台词表都在里面。

    不额外要求调用方先造 `EpisodeScene`/`EpisodeMaterial`——整篇线的入参本来就已经
    带着这两份原料，多铺一层只会多一处会漂的转换。
    """
    scenes: list[EpisodeScene] = []
    material: MaterialByEpisode = {}
    scored_episodes: list[dict[str, Any]] = []
    for episode in episode_inputs:
        number = int(episode["number"])
        episode_id = str(episode.get("episode_id") or f"ep{number}")
        if episode.get("conflict_scores"):
            scored_episodes.append(episode)
        for window in episode.get("conflict_scores") or []:
            try:
                scenes.append(
                    EpisodeScene(
                        episode_id=episode_id,
                        number=number,
                        scene_index=int(window.get("scene_index") or 0),
                        start=float(window["start"]),
                        end=float(window["end"]),
                        score=int(float(window["score"])),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        asr = [
            AsrSegment(
                start=float(seg["start"]), end=float(seg["end"]), text=str(seg.get("text") or "")
            )
            for seg in (episode.get("segments") or [])
            if str(seg.get("text") or "").strip()
        ]
        material[episode_id] = EpisodeMaterial(number=number, asr=asr)
    base = build_candidates(
        scenes,
        material,
        min_score=min_score,
        max_gap_s=max_gap_s,
        max_span_s=max_span_s,
    )
    # 素材没算过冲突分就等于没有候选表：回旧链路，不编造（含视觉/静默补充）。
    if not scored_episodes:
        return base
    extras: list[Candidate] = []
    for episode in scored_episodes:
        extras.extend(
            _visual_change_extras(
                episode, material, min_score=min_score, max_span_s=max_span_s
            )
        )
        extras.extend(
            _silence_extras(episode, material, min_score=min_score, max_span_s=max_span_s)
        )
    if not extras:
        return base
    return _merge_extras(base, extras, max_per_episode=_MAX_EXTRA_PER_EPISODE)
