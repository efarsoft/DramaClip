"""长剧情模式（2026-12-07 新增；2026-12-28 质量优先修订）：连放几集，像一口气连着追剧。

与「原声直出」的分界：原声直出是**单集**按时间序连播；长剧情是**同一部剧连续多集**
的窗口，一集接一集往下走，集间按播出顺序只进不退、不跳集（集内时间序、集间不倒退）。

编排从「每集独立 top5 拼盘」改为「先定跨集戏弧、再排每集因果链」：
- 先按窗口里每集最强一场构建确定性故事弧（写入 `PlanData.storyline`，与故事线同型）；
- 每集 = 一句导语（承接上集局面变化）→ 冲突段（集首钩子/承接 + 2~3 个冲突峰 +
  必要的因果过场/桥段）→ 集尾真实悬念（优先把停在钩子标点上的最靠后场景收进来）。

窗口宽度可配 2–5 集（默认 3）；集数与每集峰数是成本参考值，不是质量/失败判据。
窗口本身由 `flows.narration._binge_variants` 选（K 条 = K 个互不重叠的连续集窗口），
这里只负责把选定的窗口编排成时间轴。
"""

from __future__ import annotations

import math

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import casting, long_story
from dramaclip.engines.narration.casting import EpisodeScene, MaterialByEpisode
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    StoryBeat,
    Storyline,
    StrategySpec,
    TimelineSegment,
)

# 成本参数默认值（控制每方案集数/每集峰数/单峰画面开销），不是质量/失败判据：
# 成片质量优先于时长；可在 settings 用 narration.cost.long_* 调整，非法值回落默认。
MAX_EPISODES_PER_PLAN = long_story.WINDOW_DEFAULT
#: 每集默认最多放几个冲突峰（成本参考值，非硬配额）；再少也要给 2 个。
PEAKS_PER_EPISODE = 3
PEAKS_MIN = 2
#: 导语窗默认 5s 约 22 字，够说清「上一集之后到什么局面」。
INTRO_S = 5.0
#: 单个原声峰的默认上限（与 A3 收缩口径同量级），下限沿用 casting 的两秒线。
PEAK_MAX_S = 8.0

#: 集尾悬念的「停在钩子上」标点：问句、感叹、省略都算没说完。
_HOOK_TAILS = ("？", "?", "！", "!", "…", "...")

_VOICE_INTRO = "zh-CN-YunxiNeural"

# 槽位 brief 具名（B 批模式配置化）：提示词登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`，不直抄常量。
LONG_INTRO_FIRST_BRIEF = (
    "开场导语：一句话点出这一集最狠的一步（谁对谁做了什么），"
    "让没看上一集的人也知道现在到哪一步；不点评、不复述台词、不预告后情"
)
LONG_INTRO_NEXT_BRIEF = (
    "承接导语：一句话交代上一集之后局面怎么变了，再说这一集最狠的一步；"
    "不复述、不预告后情"
)


def _cost_float(settings: dict[str, str] | None, key: str, default: float) -> float:
    raw = str((settings or {}).get(key) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


def _cost_int(settings: dict[str, str] | None, key: str, default: int) -> int:
    raw = str((settings or {}).get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _plain(text: str) -> str:
    """只留字母数字与汉字：引文与台词做粗匹配用。"""
    return "".join(ch for ch in str(text or "") if ch.isalnum())


def _scene_for_quote(
    episode_scenes: list[EpisodeScene],
    quote: str,
    material: MaterialByEpisode | None,
) -> EpisodeScene | None:
    """把故事弧引文落回该集场景：命中引文所在 ASR 句的场景。"""
    needle = _plain(quote)
    if not needle or not episode_scenes or material is None:
        return None
    entry = material.get(episode_scenes[0].episode_id)
    if entry is None:
        return None
    for seg in entry.asr:
        line = _plain(str(seg.text or ""))
        if not line or (needle not in line and line not in needle):
            continue
        for scene in episode_scenes:
            if scene.start - 0.05 <= float(seg.start) < scene.end + 0.05:
                return scene
    return None


def _episode_anchors(
    groups: list[tuple[int, list[EpisodeScene]]],
    storyline: Storyline | None,
    material: MaterialByEpisode | None,
) -> dict[int, EpisodeScene]:
    """先定弧后选场：每集锚定故事弧对应场景；无弧/对不上时回退该集最强场景。"""
    beats_by_episode: dict[int, list[StoryBeat]] = {}
    if storyline is not None:
        for beat in [*storyline.beats, storyline.climax, storyline.ending]:
            if beat is not None:
                beats_by_episode.setdefault(int(beat.episode), []).append(beat)
    anchors: dict[int, EpisodeScene] = {}
    for number, episode_scenes in groups:
        if not episode_scenes:
            continue
        anchor: EpisodeScene | None = None
        for beat in beats_by_episode.get(number, []):
            anchor = _scene_for_quote(episode_scenes, beat.quote, material)
            if anchor is not None:
                break
        anchors[number] = anchor or min(episode_scenes, key=casting.score_order)
    return anchors


def _arc_from_anchors(
    groups: list[tuple[int, list[EpisodeScene]]],
    anchors: dict[int, EpisodeScene],
    material: MaterialByEpisode | None,
) -> Storyline:
    """由每集锚点场景构建跨集故事弧（先定弧再选场的确定性兜底）。"""
    beats: list[StoryBeat] = []
    best: tuple[int, int] | None = None
    climax: StoryBeat | None = None
    for number, episode_scenes in groups:
        anchor = anchors.get(number)
        if anchor is None or not episode_scenes:
            continue
        beat = StoryBeat(episode=number, quote=_strongest_quote(anchor, material))
        beats.append(beat)
        rank = (anchor.score, number)
        if best is None or rank > best:
            best = rank
            climax = beat
    return Storyline(beats=beats, climax=climax, ending=beats[-1] if beats else None)


def _arc_covers_groups(
    storyline: Storyline | None, groups: list[tuple[int, list[EpisodeScene]]]
) -> bool:
    if storyline is None:
        return False
    episodes = {
        int(beat.episode)
        for beat in [*storyline.beats, storyline.climax, storyline.ending]
        if beat is not None
    }
    wanted = {number for number, scenes in groups if scenes}
    return len(wanted) >= 2 and wanted <= episodes


def _episode_groups(
    scenes: list[EpisodeScene], episode_numbers: list[int] | None
) -> list[tuple[int, list[EpisodeScene]]]:
    """按集号分组并按集号升序排列；`episode_numbers` 给了就只留那几集。

    集号顺序 = 播出顺序，这是长剧情唯一的叙事骨架——不按冲突分重排，否则观众
    会看到「第 3 集 → 第 1 集」的跳跃，连播感立刻断掉。
    """
    wanted = set(episode_numbers) if episode_numbers else None
    buckets: dict[int, list[EpisodeScene]] = {}
    for scene in scenes:
        if wanted is not None and scene.number not in wanted:
            continue
        buckets.setdefault(scene.number, []).append(scene)
    return [
        (number, sorted(items, key=_scene_key))
        for number, items in sorted(buckets.items())
    ]


def _scene_key(scene: EpisodeScene) -> tuple[float, int]:
    return (scene.start, scene.scene_index)


def _strongest_quote(scene: EpisodeScene, material: MaterialByEpisode | None) -> str:
    """该场景内最强金句的台词文本（无原料/无台词返回空串）。"""
    if material is None:
        return ""
    entry = material.get(scene.episode_id)
    if entry is None:
        return ""
    line, _span = casting.strongest_line(scene, entry.asr)
    return str(line or "")


def _tail_line(scene: EpisodeScene, material: MaterialByEpisode | None) -> str | None:
    """场景窗口内最后一句台词（无原料/无台词返回 None）。"""
    entry = (material or {}).get(scene.episode_id)
    if entry is None:
        return None
    inside = [seg for seg in entry.asr if seg.start < scene.end and seg.end > scene.start]
    if not inside:
        return None
    tail = max(inside, key=lambda seg: (seg.end, seg.start))
    return str(tail.text or "").strip()


def _closing_scene(
    episode_scenes: list[EpisodeScene],
    material: MaterialByEpisode | None,
    best: int,
) -> EpisodeScene | None:
    """集尾真实悬念：窗口末尾台词收在钩子标点上的最靠后场景；弱场景也兜底收。"""
    candidates: list[EpisodeScene] = []
    for scene in episode_scenes:
        tail = _tail_line(scene, material)
        if tail is not None and tail.endswith(_HOOK_TAILS):
            candidates.append(scene)
    if not candidates:
        return None
    preferred = [scene for scene in candidates if scene.score >= 0.5 * best]
    return max(preferred or candidates, key=_scene_key)


def _select_episode_scenes(
    episode_scenes: list[EpisodeScene],
    *,
    peaks_per_episode: int,
    material: MaterialByEpisode | None,
    anchor: EpisodeScene | None = None,
) -> list[EpisodeScene]:
    """单集因果链：冲突峰 topN + 集尾悬念 + 集首钩子 + 必要因果桥段（按时间序）。

    - 必须先取冲突峰，再强制补集尾悬念、补集首钩子和相邻场景间的因果过场；
    - 每个集块最终按 (start, scene_index) 排序，集内时间序不可乱。
    """
    ranked = sorted(episode_scenes, key=casting.score_order)
    if not ranked:
        return []
    best = ranked[0].score
    chosen: dict[tuple[float, int], EpisodeScene] = {
        _scene_key(scene): scene for scene in ranked[:peaks_per_episode]
    }
    if anchor is not None:
        chosen[_scene_key(anchor)] = anchor
        best = max(best, anchor.score)
    closing = _closing_scene(episode_scenes, material, best)
    if closing is not None:
        chosen[_scene_key(closing)] = closing
    earliest = min(chosen.values(), key=_scene_key)
    before = [
        scene
        for scene in episode_scenes
        if _scene_key(scene) < _scene_key(earliest) and scene.score >= 0.7 * best
    ]
    if before:
        opener = min(before, key=_scene_key)
        chosen[_scene_key(opener)] = opener
    ordered = sorted(chosen.values(), key=_scene_key)
    for left, right in zip(ordered, ordered[1:], strict=False):
        between = [
            scene
            for scene in episode_scenes
            if _scene_key(left) < _scene_key(scene) < _scene_key(right)
            and _scene_key(scene) not in chosen
        ]
        if not between:
            continue
        bridge = max(between, key=lambda s: (s.score, -s.start))
        if bridge.score >= 0.5 * best:
            chosen[_scene_key(bridge)] = bridge
    return sorted(chosen.values(), key=_scene_key)


def _build_arc(
    groups: list[tuple[int, list[EpisodeScene]]],
    material: MaterialByEpisode | None,
) -> Storyline:
    """无外部故事弧时的兜底：每集最强场景为锚构建跨集弧。"""
    anchors = _episode_anchors(groups, None, material)
    return _arc_from_anchors(groups, anchors, material)


def _append_episode_block(
    timeline: list[TimelineSegment],
    texts: list[NarrationText],
    *,
    peaks: list[EpisodeScene],
    position: int,
    number: int,
    material: MaterialByEpisode | None,
    settings: dict[str, str] | None,
    intro_s: float,
    peak_max_s: float,
) -> None:
    """把一个集块（导语 + 原声段）追加进时间轴与文案表。"""
    first = peaks[0]
    intro_id = f"long{number}-intro"
    intro_start = round(first.start, 3)
    intro_end = round(min(first.start + intro_s, first.end), 3)
    if intro_end - intro_start < 1.0:
        # 场景本身短于 1s：导语至少占 1s（集内画面连续，越过场景边界不越集）
        intro_end = round(intro_start + 1.0, 3)
    timeline.append(
        TimelineSegment(
            episode_id=first.episode_id,
            start=intro_start,
            end=intro_end,
            audio="ducked",
            narration_id=intro_id,
        )
    )
    texts.append(
        NarrationText(
            id=intro_id,
            brief=llm_prompts.current_text(
                settings or {},
                "brief.long_intro_first" if position == 0 else "brief.long_intro_next",
            ),
            role=f"第{number}集导语",
            voice=_VOICE_INTRO,
        )
    )

    cursor = intro_end
    for scene in peaks:
        start = max(scene.start, cursor)
        if start >= scene.end - 1.0:
            continue
        span = casting.strongest_span_of(material, scene)
        length = min(casting.fit_scene_window(scene.end - start, span), peak_max_s)
        if span is not None:
            raw_start, raw_end = casting.scene_window_on_span(scene, span, length)
            start = max(raw_start, start)
        else:
            raw_start, raw_end = start, min(start + length, scene.end)
        end = round(raw_end, 3)
        start = round(max(raw_start, cursor), 3)
        if end - start < casting.SCENE_WINDOW_MIN_S:
            continue
        timeline.append(
            TimelineSegment(
                episode_id=scene.episode_id,
                start=start,
                end=end,
                audio="original",
            )
        )
        cursor = end


def build_long_story(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    episode_numbers: list[int] | None = None,
    settings: dict[str, str] | None = None,
    storyline: Storyline | None = None,
) -> PlanData:
    """连续多集窗口：先定跨集戏弧，再在弧上排每集因果链原声段。"""
    max_episodes = long_story.window_width(settings)
    peaks_per_episode = max(
        PEAKS_MIN,
        _cost_int(settings, "narration.cost.long_peaks_per_episode", PEAKS_PER_EPISODE),
    )
    peak_max_s = _cost_float(settings, "narration.cost.long_peak_max_s", PEAK_MAX_S)
    intro_s = _cost_float(settings, "narration.cost.long_intro_s", INTRO_S)
    groups = _episode_groups(scenes, episode_numbers)[:max_episodes]
    if not groups:
        return PlanData(mode="long_story", strategy=strategy)

    anchors = _episode_anchors(groups, storyline, material)
    arc = (
        storyline
        if _arc_covers_groups(storyline, groups)
        else _arc_from_anchors(groups, anchors, material)
    )
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    for position, (number, episode_scenes) in enumerate(groups):
        peaks = _select_episode_scenes(
            episode_scenes, peaks_per_episode=peaks_per_episode, material=material,
            anchor=anchors.get(number),
        )
        if not peaks:
            continue
        _append_episode_block(
            timeline,
            texts,
            peaks=peaks,
            position=position,
            number=number,
            material=material,
            settings=settings,
            intro_s=intro_s,
            peak_max_s=peak_max_s,
        )
    return PlanData(
        mode="long_story",
        timeline=timeline,
        narration_texts=texts,
        strategy=strategy,
        storyline=arc,
    )
