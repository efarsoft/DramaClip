"""九种解说模式的编排器（原案第六章）。W4：raw_clip + intro_narration。
"""

from __future__ import annotations

import difflib
import re
from typing import cast

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import angle_evidence, feasibility, raw_variants
from dramaclip.engines.narration import overlap as source_overlap
from dramaclip.engines.narration.casting import (
    EpisodeScene,
    MaterialByEpisode,
    episode_order,
    has_dialogue,
    scene_paradox_ratio,
    scene_visual_score,
    score_order,
)
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    RawSourceMode,
    StoryBeat,
    Storyline,
    StoryWindow,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.story_contract import closing_brief
from dramaclip.engines.semantic.models import HighlightSegment

# raw_clip 筛选（原案 6.7）：冲突≥70、单场景 3-25s
RAW_CLIP_MIN_SCORE = 70
_RAW_CLIP_MIN_S = 3.0
_RAW_CLIP_MAX_S = 25.0
_RAW_CLIP_FALLBACK_COUNT = 6  # 门槛放宽兜底的条数上限（不再借 len(highlights) 张冠李戴）
# 画面加成权重（v0.2.5 3.2）：窗级有效分 = 冲突分 + (窗内 watch_score 均值 - 5) × 本权重。
# watch_score 1~10 → 加成 ±10 上界，冲突分仍是主导项；5.0 中性（与 intro 双因子
# 的 scene_visual_score 同源），无画面轨的集加成恒 0——黄金集（无画面轨 fixture）
# 选段零漂移即由此保证（对拍 tools/quality_eval --check）。
_RAW_CLIP_VISUAL_W = 2.0
# 候选窗超过该比例已在既往采用方案中出现时优先避开；避重后候选不足 3 条则放宽，
# 不能为了不重复让整条方案空掉。
_RAW_HISTORY_LIMIT = 0.60
# 软时长容差：台词完整优先，允许句界/因果扩窗带来的超支；低于目标 75% 时继续补窗。
_RAW_DURATION_OVERSHOOT = 1.25
_RAW_DURATION_UNDERSHOOT = 0.75
_RAW_CROSS_EPISODE_PENALTY = 8.0
_INTRO_PARADOX_BONUS = 0.3  # 开场首帧的视觉反差加成上限（乘性，最猛 +30%）
_INTRO_MAX_S = 30.0  # 片头段保守时长（TTS 实际时长在导出时回填）
_INTRO_SLOT_ID = "intro-1"
_CTA_SLOT_ID = "cta-1"
_CTA_FALLBACK_S = 2.0

_ADJACENT_GAP_S = 1.5  # 邻接合并阈值：同集间隙 ≤1.5s（基本贴合）才合并；间隙大的各自成段保留节奏
# 对拍依据（2026-10-23，dev 活库 8 条 ready 方案 43 处同集相邻间隙）：
# 1.0-1.5s「三线不一致区」仅 1 处（2.3%）——邻接合并先吃掉 ≤1.5s 的间隙，
# 三线（1.5/1.0/1.0）不齐无实际危害，维持不统一。

# 槽位 brief 具名（B 批模式配置化）：提示词登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`——用户的覆盖在这里生效，不直抄常量。
INTRO_HOOK_BRIEF = (
    "片头钩子：第一句必须是冲突/反差本体（具体动作、台词或反差事实，"
    "禁止氛围铺垫或行为指令占首句）；第二句起可行为指令句式预设观看反应"
    "（「看这集的时候小点声笑，容易梦醒」式），两三句把最大冲突抛出来，"
    "不要复述剧情梗概"
)
INTRO_CTA_BRIEF = closing_brief("留缺口，不超过十五字，禁止剧透最大反转")

_SOURCE_MODES: tuple[RawSourceMode, ...] = ("auto", "cross", "single")


def _raw_source_mode(raw_options: object) -> RawSourceMode:
    """从策略的 raw 段取取材偏好；缺省或非法值回退 auto（与 RawClipOptions 默认一致）。"""
    value = getattr(raw_options, "source_mode", "auto")
    if value in _SOURCE_MODES:
        return cast(RawSourceMode, value)
    return "auto"


def _merge_adjacent(ordered: list[EpisodeScene]) -> list[EpisodeScene]:
    """邻接合并：同集且首尾间隙 ≤`_ADJACENT_GAP_S` 的选中场景合成一个连续块。

    纯冲突分排序会让时间轴在高分场景之间反复横跳（真机 raw_clip 20 段 11 跳场
    实证）——相邻的高分场景本就是连续剧情，合并成块播放，块内不再跳场，
    叙事完整度优先于碎片化快切。
    """
    if not ordered:
        return ordered
    merged: list[EpisodeScene] = [ordered[0]]
    for scene in ordered[1:]:
        last = merged[-1]
        if (
            scene.episode_id == last.episode_id
            and 0.0 <= scene.start - last.end <= _ADJACENT_GAP_S
        ):
            merged[-1] = EpisodeScene(
                episode_id=last.episode_id,
                number=last.number,
                scene_index=last.scene_index,
                start=last.start,
                end=scene.end,
                score=max(last.score, scene.score),
            )
        else:
            merged.append(scene)
    return merged


def _window_visual_bonus(
    material: MaterialByEpisode | None, scene: EpisodeScene
) -> float:
    """窗级画面加成（v0.2.5 3.2）：watch_score 均值偏离中性 5 的加权值（±10 上界）。

    分布统计落**均值**——与开场双因子的 scene_visual_score 同源同口径，不另造
    第二套画面判据；无画面轨的集（material 缺键/frames 空）恒 0，选段行为与
    3.2 之前逐字节一致。
    """
    if material is None:
        return 0.0
    return (scene_visual_score(material, scene) - 5.0) * _RAW_CLIP_VISUAL_W


def _scene_key(scene: EpisodeScene) -> tuple[str, float, float]:
    return (scene.episode_id, round(float(scene.start), 3), round(float(scene.end), 3))


# 故事线引文 → 该集台词段的时间窗：整句包含优先，其次模糊相似；低于此值视为没对上。
_LINE_QUOTE_MIN_SIM = 0.55
# 投流切片保底时长：锚点拍点合起来太短（< 8s）时从线内补一段最高分背景窗。
_LINE_PULL_MIN_S = 8.0
# 线内背景窗补窗上限：只补线内高分窗，不把整集撒网收回来。
_LINE_CONTEXT_LIMIT = 2


def _anchor_time_window(
    material: MaterialByEpisode, episode_id: str, quote: str
) -> tuple[float, float] | None:
    """在 material 的台词表里找引文所在句的时间窗；找不到返回 None。"""
    entry = material.get(episode_id)
    if entry is None:
        return None
    target = angle_evidence.normalize(quote)
    if not target:
        return None
    best: tuple[float, float, float, float] | None = None
    for seg in entry.asr:
        text = str(seg.text or "").strip()
        norm = angle_evidence.normalize(text)
        if not norm:
            continue
        if target in norm or norm in target:
            score = 1.0
        else:
            score = difflib.SequenceMatcher(None, target, norm).ratio()
        key = (score, -abs(len(norm) - len(target)))
        if best is None or key > (best[0], best[1]):
            best = (
                key[0],
                key[1],
                float(getattr(seg, "start", 0.0)),
                float(getattr(seg, "end", 0.0)),
            )
    if best is None or best[0] < _LINE_QUOTE_MIN_SIM:
        return None
    return best[2], best[3]


def _resolve_line_anchors(
    storyline: Storyline,
    scenes: list[EpisodeScene],
    material: MaterialByEpisode | None,
) -> list[tuple[str, int, str, float, float]]:
    """故事线拍点 → (role, 集号, 接地引文, 起点, 止点)；material 缺/对不上原句返回空表。"""
    if material is None:
        return []
    number_to_id: dict[int, str] = {}
    for episode_id, entry in material.items():
        number_to_id[int(entry.number)] = episode_id
    for scene in scenes:
        number_to_id.setdefault(int(scene.number), scene.episode_id)
    items: list[tuple[str, StoryBeat]] = [("beat", beat) for beat in storyline.beats]
    if storyline.climax is not None:
        items.append(("climax", storyline.climax))
    if storyline.ending is not None:
        items.append(("ending", storyline.ending))
    anchors: list[tuple[str, int, str, float, float]] = []
    for role, beat in items:
        number = int(beat.episode)
        quote = str(getattr(beat, "quote", "") or "").strip()
        matched_id = number_to_id.get(number)
        if matched_id is None or not quote:
            continue
        span = _anchor_time_window(material, matched_id, quote)
        if span is None:
            continue
        anchors.append((role, number, quote, span[0], span[1]))
    return anchors


def _scene_for_anchor(
    anchor: tuple[str, int, str, float, float],
    pool: list[EpisodeScene],
    number_to_id: dict[int, str],
) -> EpisodeScene | None:
    """给拍点在候选池里找承接窗：时间相交优先（重叠最长→分高），否则最近的窗。"""
    _role, number, _quote, start, end = anchor
    episode_id = number_to_id.get(number)
    if episode_id is None:
        return None
    in_episode = [scene for scene in pool if scene.episode_id == episode_id]
    if not in_episode:
        return None

    def _overlap(scene: EpisodeScene) -> float:
        return max(0.0, min(float(scene.end), end) - max(float(scene.start), start))

    best = max(in_episode, key=lambda s: (_overlap(s), s.score, -abs(float(s.start) - start)))
    if _overlap(best) > 0:
        return best
    return min(
        in_episode,
        key=lambda s: (
            min(abs(float(s.start) - end), abs(start - float(s.end))),
            -s.score,
        ),
    )


def _apply_history_filter(
    pool: list[EpisodeScene],
    anchors_keys: set[tuple[str, float, float]],
    history_spans: source_overlap.Spans | None,
    avoid_history: bool,
) -> list[EpisodeScene]:
    """历史避重：锚点拍点永不剔（线本身），其余窗重叠超阈才避。"""
    if not history_spans or not avoid_history:
        return pool
    fresh = [
        scene
        for scene in pool
        if _scene_key(scene) in anchors_keys
        or source_overlap.window_overlap_ratio(
            history_spans, scene.episode_id, scene.start, scene.end
        )
        < _RAW_HISTORY_LIMIT
    ]
    return fresh if len(fresh) >= min(3, len(pool)) else pool


def _build_line_raw_clip(
    scenes: list[EpisodeScene],
    candidates: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode,
    history_spans: source_overlap.Spans | None,
    storyline: Storyline,
    promo_task: str,
) -> PlanData | None:
    """按故事线选窗（2026-12-23）：同一条线三种交付形态剪出不同的片。

    - 投流切片 pull_new：只打这一条最强冲突链——climax 前置开场（hook-first），
      其余拍点时间序，结尾停在 ending；拍点合计太短时线内补最多 2 段高分窗。
    - 结尾钩子片 follow_next：时间序，在线内从埋线铺到 ending，最后一段卡在
      ending（悬念未决窗）；ending 之后的线内窗不收。
    - 二创回顾 retain：线内跨集名场面按冲突分降序、跳时间序（高光混剪形态）。
    - 未指定形态 / 兜底线：等价于结尾钩子片的时间序线内选场。

    返回 None 表示故事线拍点在素材里定位不到（引文对不上台词）——调用方退回老路径，
    不让一条对不上的线把整条方案判空。
    """
    number_to_id: dict[int, str] = {
        int(entry.number): episode_id for episode_id, entry in material.items()
    }
    for scene in scenes:
        number_to_id.setdefault(int(scene.number), scene.episode_id)
    anchors = _resolve_line_anchors(storyline, scenes, material)
    if not anchors:
        return None
    # 拍点 → 承接窗（优先候选池，候选池没有就看全部场景）。
    resolved: list[tuple[str, int, str, EpisodeScene]] = []
    for anchor in anchors:
        picked = _scene_for_anchor(anchor, candidates, number_to_id) or _scene_for_anchor(
            anchor, scenes, number_to_id
        )
        if picked is None:
            continue
        role, number, quote, _start, _end = anchor
        resolved.append((role, number, quote, picked))
    if not resolved:
        return None
    anchor_scene_list: list[EpisodeScene] = []
    seen_keys: set[tuple[str, float, float]] = set()
    anchor_keys: set[tuple[str, float, float]] = set()
    for _role, _number, _quote, scene in resolved:
        key = _scene_key(scene)
        anchor_keys.add(key)
        if key not in seen_keys:
            seen_keys.add(key)
            anchor_scene_list.append(scene)
    anchor_episode_ids = {scene.episode_id for scene in anchor_scene_list}
    climax_scene = next((scene for role, _n, _q, scene in resolved if role == "climax"), None)
    ending_scene = next((scene for role, _n, _q, scene in resolved if role == "ending"), None)
    form = promo_task if promo_task in ("pull_new", "follow_next", "retain") else "follow_next"
    raw_options = getattr(strategy, "raw", None)
    avoid_history = bool(getattr(raw_options, "avoid_history", True))
    target_duration = getattr(raw_options, "target_duration_s", None)
    source_mode: RawSourceMode = _raw_source_mode(raw_options)
    flavor = getattr(raw_options, "variant_flavor", None) if form == "retain" else None
    if form == "retain":
        # 二创回顾：线内各集名场面（候选池全量），按冲突分降序取——不挑「线」的顺序。
        pool = raw_variants.retain_pool(list(candidates), anchor_episode_ids)
    else:
        # 时间序形态：以最早拍点为起点、ending 为终点，只收线上这段窗口。
        stop = ending_scene or max(anchor_scene_list, key=episode_order)
        stop_key = episode_order(stop)
        start = min(anchor_scene_list, key=episode_order)
        start_key = episode_order(start)
        context: list[EpisodeScene] = []
        for scene in candidates:
            key = _scene_key(scene)
            if key in anchor_keys:
                continue
            if scene.episode_id not in anchor_episode_ids:
                continue
            if not (start_key <= episode_order(scene) <= stop_key):
                continue
            context.append(scene)
        context.sort(key=lambda scene: (-scene.score, episode_order(scene)))
        if form == "pull_new":
            # 投流切片只打一条最强链：拍点为主；拍点太短才线内补最多 2 段高分窗。
            anchor_duration = sum(scene.end - scene.start for scene in anchor_scene_list)
            budget_context = (
                context[:_LINE_CONTEXT_LIMIT] if anchor_duration < _LINE_PULL_MIN_S else []
            )
            pool = [*anchor_scene_list, *budget_context]
        else:
            # 结尾钩子片 / 兜底：线内上下文按时间序收进来，至少 3 段；不足才放宽到线内其余高分窗。
            pool = [*anchor_scene_list, *context]
            if len(pool) < 3:
                extras = [
                    scene
                    for scene in candidates
                    if _scene_key(scene) not in {_scene_key(item) for item in pool}
                ]
                extras.sort(key=lambda scene: (-scene.score, episode_order(scene)))
                pool = [*pool, *extras[: 3 - len(pool)]]
    # 去重 + 历史避重（锚点永不剔）
    deduped: dict[tuple[str, float, float], EpisodeScene] = {}
    for scene in pool:
        deduped.setdefault(_scene_key(scene), scene)
    pool = _apply_history_filter(list(deduped.values()), anchor_keys, history_spans, avoid_history)
    if form != "retain":
        # single 偏好：只留最高分集（拍点不在那集就保拍点所在集），与老路径同语义。
        if source_mode == "single":
            scores_by_ep: dict[str, float] = {}
            for scene in pool:
                scores_by_ep[scene.episode_id] = max(
                    scores_by_ep.get(scene.episode_id, 0.0), scene.score
                )
            if scores_by_ep:
                best_ep = max(scores_by_ep, key=lambda key: scores_by_ep[key])
                scoped = [scene for scene in pool if scene.episode_id == best_ep]
                if len(scoped) >= 3:
                    pool = scoped
        stop_scene = ending_scene
        if stop_scene is not None:
            stop_key = episode_order(stop_scene)
            kept = [
                scene
                for scene in pool
                if _scene_key(scene) in anchor_keys or episode_order(scene) <= stop_key
            ]
            pool = kept or pool
        pool.sort(key=episode_order)
    # 软时长预算：锚点拍点带加分（+1000），保证预算筛选先保线、再保高光。
    selected_scores = {_scene_key(scene): scene.score for scene in pool}
    ordered = sorted(pool, key=score_order if form == "retain" else episode_order)
    if target_duration or flavor:
        boosted = [
            scene.model_copy(
                update={"score": scene.score + (1000 if _scene_key(scene) in anchor_keys else 0)}
            )
            for scene in ordered
        ]
        budgeted = (
            raw_variants.select_cross_episode_windows(boosted, target_duration, source_mode)
            if flavor
            else _select_duration_budget(boosted, target_duration, source_mode)
        )
        # _select_duration_budget 返回时间序：retain 需要还原冲突分序
        if form == "retain":
            budgeted.sort(
                key=lambda scene: (
                    -selected_scores.get(_scene_key(scene), scene.score),
                    episode_order(scene),
                )
            )
        ordered = budgeted
    timeline = _fit_duration(ordered, strategy)
    timeline = _snap_windows_to_dialogue(timeline, material)
    timeline = extend_openings_over_connectives(timeline, material)
    timeline = extend_endings_over_dialogue_chains(timeline, material)
    timeline = _retract_unanswered_questions(timeline, material)
    # 形态重排（句界吸附/扩窗都按时间序做完，再换播放顺序）。
    keys_in_order = [_scene_key(scene) for scene in ordered]
    if len(timeline) == len(keys_in_order) and timeline:
        indices = list(range(len(timeline)))
        climax_idx = next(
            (
                i
                for i, key in enumerate(keys_in_order)
                if climax_scene is not None and key == _scene_key(climax_scene)
            ),
            None,
        )
        ending_idx = next(
            (
                i
                for i, key in enumerate(keys_in_order)
                if ending_scene is not None and key == _scene_key(ending_scene)
            ),
            None,
        )
        if form == "pull_new" and climax_idx is not None:
            rest = [i for i in indices if i != climax_idx and i != ending_idx]
            new_indices = [climax_idx, *rest]
            if ending_idx is not None and ending_idx != climax_idx:
                new_indices.append(ending_idx)
            indices = new_indices
        elif form == "retain":
            indices.sort(
                key=lambda i: (
                    -selected_scores.get(keys_in_order[i], 0),
                    i,
                )
            )
        elif ending_idx is not None and indices:
            # 时间序形态：结尾必须停在 ending 窗（后面若有线内窗挪到 ending 前）。
            rest = [i for i in indices if i != ending_idx]
            indices = [*rest, ending_idx]
        timeline = [timeline[i] for i in indices]
        # 记录拍点 → 最终窗口（方案卡「线内取场」摘要用）：按重排前的对齐下标取段。
        segment_by_chrono = {orig: timeline[pos] for pos, orig in enumerate(indices)}
        window_by_key: dict[tuple[str, float, float], StoryWindow] = {}
        for i, key in enumerate(keys_in_order):
            seg = segment_by_chrono.get(i)
            if seg is not None:
                window_by_key[key] = StoryWindow(episode=0, quote="", start=seg.start, end=seg.end)
        windows: list[StoryWindow] = []
        seen_windows: set[tuple[str, int, float]] = set()
        for role, number, quote, scene in resolved:
            base = window_by_key.get(_scene_key(scene))
            if base is None:
                continue
            dedupe_key = (role, number, round(base.start, 1))
            if dedupe_key in seen_windows:
                continue
            seen_windows.add(dedupe_key)
            windows.append(
                StoryWindow(
                    episode=number,
                    quote=quote,
                    start=round(base.start, 3),
                    end=round(base.end, 3),
                    role=role,
                )
            )
        plan = PlanData(
            mode="raw_clip",
            timeline=timeline,
            strategy=strategy,
            storyline=Storyline(
                beats=list(storyline.beats),
                climax=storyline.climax,
                ending=storyline.ending,
                windows=windows,
            ),
        )
        return raw_variants.finish_variant(plan, material, strategy)
    plan = PlanData(mode="raw_clip", timeline=timeline, strategy=strategy, storyline=storyline)
    return raw_variants.finish_variant(plan, material, strategy)


def build_raw_clip(
    scenes: list[EpisodeScene],
    highlights: list[HighlightSegment],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    history_spans: source_overlap.Spans | None = None,
    *,
    storyline: Storyline | None = None,
    promo_task: str = "",
) -> PlanData:
    """纯原片剪辑编排：有台词在场的高冲突场景。零加工（不遮罩）。

    预告式开场（最高冲突前置）曾是设计，真机 2026-10-20 被业主否掉：无解说模式
    里一段 3.6 秒的异集无台词动作孤插当开场，观众只会莫名其妙——预告式开场
    需要旁白兜底（片头解说有），本模式的卖点是「原声台词高光合集」，要的是连贯。
    因此：①不前置；②候选必须有台词在场（material 可注入时过滤哑段，过滤后
    不足三条或缺该集原料时回退，可用性优先）。

    2026-12-23 故事线选窗：带 storyline（拍点/爆点/结尾，均已逐句接地）时改走
    `_build_line_raw_clip`——按线选场、按交付形态（promo_task）重排：投流切片
    只打一条最强链且 climax 前置、结尾钩子片时间序收在 ending、二创回顾按冲突
    分降序跳时间序。没有 storyline（旧角度/对不上原句）时保持原时间序高光合集。

    门槛判定吃**窗级综合分**（v0.2.5 3.2）：冲突分 + 画面加成（见
    `_window_visual_bonus`）——视觉炸裂的台词窗不再被冲突线一刀切掉；排序仍是
    纯时间序（episode_order），画面项只动「进不进池」不动「先后次序」。
    """
    if not scenes:
        return PlanData(mode="raw_clip", strategy=strategy)
    candidates = [
        scene
        for scene in scenes
        if scene.score + _window_visual_bonus(material, scene) >= RAW_CLIP_MIN_SCORE
        and _RAW_CLIP_MIN_S <= scene.end - scene.start <= _RAW_CLIP_MAX_S
    ]
    if material is not None:
        voiced = [scene for scene in candidates if has_dialogue(material, scene)]
        if len(voiced) >= 3:
            candidates = voiced
    # 分数不足时放宽到全部场景（按冲突分取头部，保证可用性）；**台词过滤不放宽**：
    # 「原声台词高光合集」混进哑段比少一段更伤（真机 2026-10-20 教训）。条数用
    # 常量不借 len(highlights)——那是另一个模式的输入量，张冠李戴（2026-10-27 审计）。
    if len(candidates) < 3:
        ranked = sorted(scenes, key=score_order)
        if material is not None:
            ranked = [scene for scene in ranked if has_dialogue(material, scene)]
        candidates = ranked[:_RAW_CLIP_FALLBACK_COUNT] or ranked

    if storyline is not None and material is not None:
        lined = _build_line_raw_clip(
            scenes, candidates, strategy, material, history_spans, storyline, promo_task
        )
        if lined is not None:
            return lined

    raw_options = getattr(strategy, "raw", None)
    avoid_history = bool(getattr(raw_options, "avoid_history", True))
    if history_spans and avoid_history:
        fresh = [
            scene
            for scene in candidates
            if source_overlap.window_overlap_ratio(
                history_spans, scene.episode_id, scene.start, scene.end
            )
            < _RAW_HISTORY_LIMIT
        ]
        # 与台词过滤同纪律：避重是排序/筛选增强，候选不够时可用性优先。
        if len(fresh) >= 3:
            candidates = fresh

    source_mode: RawSourceMode = _raw_source_mode(raw_options)
    if source_mode == "single":
        episode_scores: dict[str, float] = {}
        for scene in candidates:
            episode_scores[scene.episode_id] = max(
                episode_scores.get(scene.episode_id, 0.0), scene.score
            )
        if episode_scores:
            episode_id = max(episode_scores, key=lambda key: episode_scores[key])
            single_episode = [
                scene for scene in candidates if scene.episode_id == episode_id
            ]
            if len(single_episode) >= 3:
                candidates = single_episode

    ordered = sorted(candidates, key=episode_order)
    # 邻接合并：相邻高分场景合成连续块播放，减少时间轴反复横跳
    ordered = _merge_adjacent(ordered)
    target_duration = getattr(raw_options, "target_duration_s", None)
    ordered = _select_duration_budget(ordered, target_duration, source_mode)
    timeline = _fit_duration(ordered, strategy)
    timeline = _snap_windows_to_dialogue(timeline, material)
    timeline = extend_openings_over_connectives(timeline, material)
    timeline = extend_endings_over_dialogue_chains(timeline, material)
    timeline = _retract_unanswered_questions(timeline, material)
    plan = PlanData(mode="raw_clip", timeline=timeline, strategy=strategy)
    return raw_variants.finish_variant(plan, material, strategy)


_DIALOGUE_SNAP_EPS_S = 0.35  # 边界离句边界比这近就不算切句（字级时间戳的正常抖动）
_DIALOGUE_SNAP_MIN_KEEP_S = 2.0  # 让位吸附后窗口至少保住的时长（防 1 秒碎窗）


def _snap_windows_to_dialogue(
    timeline: list[TimelineSegment],
    material: MaterialByEpisode | None,
    *,
    fence_all: bool = False,
) -> list[TimelineSegment]:
    """原声窗边界吸附台词句边界：剪口不落在句子中间（业主 2026-10-27 实测立案）。

    raw_clip 的卖点是「原声台词高光合集」，窗口止在句中=话说到一半跳场（真机
    2026-10-27 成品 3a83fc98：14 窗 7 窗切句，开头 3.2s 窗拦腰切断一句台词）。
    止点切在句中：优先收进整句（延到句尾），会撞下一窗起点就退到句前；起点切在
    句中：优先退到句首，会撞上一窗止点就进到句后。两侧都让不动时保持原值——
    吸附是增强不是义务；无原料（material 缺该集）原样通过。

    ``fence_all=True``：把**旁白窗也当让位栅栏**（默认只认原声窗）。默认只认原声窗
    是为 cross/intro 这类「旁白占位窗渲染期整体重铺」的模式——占位不是真窗，当栅栏
    会假挡住「收进整句」（真机对拍抓回）。但剧情解说这条链的旁白窗是**候选表/剧本
    落位出的真实起止**，不是占位：呼吸窗「收进整句」会直接压到下一句旁白的起点上，
    方案被判「内段区间重叠」→ draft 不能出片（2026-12-10 业主报的真机案例：呼吸窗
    20.5-22.0 收进整句延到 22.5，下一句旁白 22.0 起）。
    """
    if material is None or not timeline:
        return timeline
    # 邻窗索引只收**原声窗**（要吸附的就是它们）；栅栏索引按 fence_all 决定收不收旁白窗
    by_episode: dict[str, list[int]] = {}
    fences_by_episode: dict[str, list[int]] = {}
    for index, segment in enumerate(timeline):
        if fence_all:
            fences_by_episode.setdefault(segment.episode_id, []).append(index)
        if (
            segment.audio == "original"
            and str(segment.narration_id or "") != "cta-1"
        ):
            by_episode.setdefault(segment.episode_id, []).append(index)
    updated = list(timeline)
    eps = _DIALOGUE_SNAP_EPS_S
    keep = _DIALOGUE_SNAP_MIN_KEEP_S

    def _to_silence(boundary: float, silences: tuple[tuple[float, float], ...]) -> float:
        """句界精修：±0.35s 内有声学静音区间就吸到区间中点（剪口落在真实停顿上）。
        无静音图/无命中原值返回——声学精修是增强不是义务。"""
        for g0, g1 in silences:
            if g0 - eps <= boundary <= g1 + eps:
                return (g0 + g1) / 2
        return boundary

    for indices in by_episode.values():
        for index in indices:
            segment = updated[index]
            if segment.audio != "original" or str(segment.narration_id or "") == "cta-1":
                continue  # 旁白占位窗（渲染期实测重排）与 CTA 重播卡（设计性重叠）不吸
            entry = material.get(segment.episode_id)
            if entry is None:
                continue
            # 吸附循环取「首个满足条件」的句子，隐含台词升序前提：库内 JSON 无
            # 排序契约（手工改库/上游变化都可能乱序），这里排序一次保住前提
            spans = sorted(
                ((seg.start, seg.end) for seg in entry.asr), key=lambda pair: pair[0]
            )
            # 栅栏取邻窗：默认只看别的原声窗；fence_all 时旁白窗也算（见 docstring）
            fences = fences_by_episode.get(segment.episode_id, indices) if fence_all else indices
            fence_pos = fences.index(index)
            prev_end = updated[fences[fence_pos - 1]].end if fence_pos > 0 else None
            next_start = (
                updated[fences[fence_pos + 1]].start if fence_pos + 1 < len(fences) else None
            )
            start, end = segment.start, segment.end
            for s0, s1 in spans:
                if s0 + eps < end < s1 - eps:  # 止点切在句中
                    if next_start is None or s1 <= next_start:
                        end = s1  # 收进整句：把话说完再跳
                    elif s0 >= start + keep:
                        end = s0  # 撞下一窗：退到句前
                    break
            for s0, s1 in spans:
                if s0 + eps < start < s1 - eps:  # 起点切在句中
                    if (prev_end is None or s0 >= prev_end) and s0 <= end - keep:
                        start = s0  # 退到句首：从话头听起
                    elif s1 <= end - keep:
                        start = s1  # 撞上一窗：进到句后
                    break
            # 声学精修（T1 质批）：句界 ±0.35s 内有真实静音区间就吸到区间中点，
            # 精修不得越邻窗栅栏；相向挤压夹没窗则整体弃精修保窗。
            refined_start = _to_silence(start, entry.silences)
            refined_end = _to_silence(end, entry.silences)
            if prev_end is not None and refined_start < prev_end:
                refined_start = start
            if next_start is not None and refined_end > next_start:
                refined_end = end
            if refined_start >= refined_end - eps:
                refined_start, refined_end = segment.start, segment.end
            start, end = refined_start, refined_end
            if (start, end) != (segment.start, segment.end):
                updated[index] = segment.model_copy(
                    update={"start": round(start, 3), "end": round(end, 3)}
                )
    return updated


def build_intro(
    body_scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    settings: dict[str, str] | None = None,
    source_durations: dict[str, float] | None = None,
) -> PlanData:
    """片头解说编排（原案 6.4）：引子旁白段（画面为**最高冲突镜**）+ 正片高光（原声）。

    首帧选镜：信息流里用户先看到画面，片头旁白讲「最大冲突」而画面却是时间序的
    平淡开场就是音画各说各话（B 项）。故把冲突最高镜前置做首帧，其余按
    `episode_order` 时间序——这是「预告式开场」（先闪高潮、再回叙事），旁白兜底
    使其成立（raw_clip 无解说已取消前置，2026-10-20）。前置用 `is` 身份比较不用
    `scene_index`：scene_index 只在一集内唯一，跨集时按 index 判会误认「开场已是
    最高冲突」而不前置。
    全等分（max 取首个）时不前置，保持原时间序。
    `material` 可选：给到时正片哑段过滤（片头 3 秒后的第一段正片是观感最贵的位置，
    混进无声动作戏代价最高）+ 原声窗台词句边界吸附（与 raw_clip 同款纪律）。
    """
    ordered = sorted(body_scenes, key=episode_order)
    if material is not None:
        voiced = [scene for scene in ordered if has_dialogue(material, scene)]
        if len(voiced) >= 2:
            ordered = voiced
    if ordered:
        # 开场选段三因子（2026-12-08）：台词冲突 × 视觉冲击力 × 视觉反差。
        # 「画面平淡但台词猛」的场景不再霸占片头黄金 3 秒；本集若有标为「视觉悖论」
        # 的帧（画面元素与身份强反差），再乘一档加成——短视频开场的通行共识是
        # 先给最强反差。无画面数据时两项都取中性（视觉 5.0、悖论 0），退化为纯冲突分。
        best = max(
            ordered,
            key=lambda s: s.score
            * scene_visual_score(material, s)
            * (1.0 + _INTRO_PARADOX_BONUS * scene_paradox_ratio(material, s)),
        )
        if ordered[0] is not best:
            ordered.remove(best)
            ordered.insert(0, best)
    timeline = _fit_duration(ordered, strategy, intro_first=True)
    if not timeline:
        return PlanData(mode="intro_narration", timeline=timeline, strategy=strategy)
    timeline = _snap_windows_to_dialogue(timeline, material)
    timeline = extend_openings_over_connectives(timeline, material)
    timeline[0] = timeline[0].model_copy(update={"narration_id": _INTRO_SLOT_ID})
    last = timeline[-1]
    # 收尾槽（cta-1）非重叠接在末场景之后（2026-10-27 审计 C8）：旧占位「重叠末场景尾部 2s」
    # 会被渲染期游标修补顶到场景后（floor=末段 end），「压尾帧」语义必然落空——按非重叠写。
    # CTA 可选：该槽承接收尾句（留缺口 + 可选导看），缺槽只作软提醒（MODE_INTRO_NO_CTA）。
    timeline.append(
        TimelineSegment(
            episode_id=last.episode_id,
            start=round(last.end, 3),
            end=round(last.end + _CTA_FALLBACK_S, 3),
            audio="narration",
            narration_id=_CTA_SLOT_ID,
        )
    )
    # 时长左移（2026-12-23 体检 P1）：片头引子/CTA 与超短同属强结构槽位，写稿前给
    # 「可用画面最多约 X 秒（约 Y 字）」的软参考；拿不到源时长时不注入（旧行为）。
    intro_room = max(timeline[0].end - timeline[0].start, 0.0)
    limit = (source_durations or {}).get(last.episode_id, 0.0)
    cta_room = max(limit - last.end, 0.0) if limit > 0 else 0.0
    return PlanData(
        mode="intro_narration",
        timeline=timeline,
        narration_texts=[
            NarrationText(
                id=_INTRO_SLOT_ID,
                # 行为指令句式来自平台高赞实证：预设观看反应比复述剧情更留人——
                # 但只能放第二句起（v0.2.5 7.3 实锤：氛围指令占黄金首句位，
                # 钩子前置不足，rhythm 全线被压）。
                brief=llm_prompts.current_text(settings or {}, "brief.intro_hook"),
                pace_note=feasibility.budget_note(intro_room),
            ),
            NarrationText(
                id=_CTA_SLOT_ID,
                # 两句制：结构与导看动作的措辞只有一份（story_contract.closing_brief）。
                # 原来写「一句留缺口并指向看全集，不超过 15 字」——缺口和导看挤进
                # 15 字，模型只能压成半句（抽检包 CTA 不成句 44/50）。
                brief=llm_prompts.current_text(settings or {}, "brief.cta_intro"),
                pace_note=feasibility.budget_note(cta_room),
            ),
        ],
        strategy=strategy,
    )


def _select_duration_budget(
    windows: list[EpisodeScene],
    target_duration_s: int | float | None,
    source_mode: RawSourceMode = "auto",
) -> list[EpisodeScene]:
    """按软时长目标从合并后的完整窗口里选段，输出仍按源片时间序。

    这里不能做秒级截断：入参窗口已经过邻接合并，后续还要做句界/因果扩窗。目标只
    决定“选哪些完整窗口”，单个长窗宁可略超也不拦腰剪断。
    """
    if not windows or not target_duration_s or target_duration_s <= 0:
        return windows
    target = float(target_duration_s)
    total = sum(scene.end - scene.start for scene in windows)
    if total <= target * _RAW_DURATION_OVERSHOOT:
        return windows

    remaining = list(windows)
    selected: list[EpisodeScene] = []
    selected_duration = 0.0
    episode_counts: dict[str, int] = {}

    while remaining:
        if selected and selected_duration >= target:
            break

        best_index = 0
        best_rank: tuple[float, float] | None = None
        near_soft_limit = selected_duration >= target * _RAW_DURATION_UNDERSHOOT
        for index, scene in enumerate(remaining):
            duration = scene.end - scene.start
            score = float(scene.score)
            if source_mode == "cross":
                score -= episode_counts.get(scene.episode_id, 0) * _RAW_CROSS_EPISODE_PENALTY
            # 已接近目标下限时，会明显冲爆软上限的长窗排到短窗之后；但候选全是
            # 长窗时仍会选一条，避免为了凑时长返回空时间轴。
            if (
                near_soft_limit
                and selected_duration + duration > target * _RAW_DURATION_OVERSHOOT
            ):
                score -= 1000.0
            candidate_rank = (score, duration)
            if best_rank is None or candidate_rank > best_rank:
                best_rank = candidate_rank
                best_index = index

        scene = remaining.pop(best_index)
        selected.append(scene)
        selected_duration += scene.end - scene.start
        episode_counts[scene.episode_id] = episode_counts.get(scene.episode_id, 0) + 1

    return sorted(selected, key=episode_order)


def _fit_duration(
    ordered: list[EpisodeScene],
    strategy: StrategySpec,
    *,
    intro_first: bool = False,
) -> list[TimelineSegment]:
    """保留编排器已选出的场景；片长服从故事，不再按 max_duration 截断。

    片头解说仍把首段画面钳到 `_INTRO_MAX_S`（TTS 槽位估计，不是成片门禁）。
    """
    del strategy  # 软参考，编排器挑选场景时可读；这里不再用来砍轴
    segments = [
        TimelineSegment(
            episode_id=scene.episode_id,
            start=round(scene.start, 3),
            end=round(scene.end, 3),
            audio="narration" if intro_first and index == 0 else "original",
        )
        for index, scene in enumerate(ordered)
    ]
    if intro_first and segments:
        first = segments[0]
        segments[0] = first.model_copy(
            update={"end": round(min(first.end, first.start + _INTRO_MAX_S), 3)}
        )
    return segments


# 公开别名：pipeline.build_plan 全模式收口用（原声窗台词句边界吸附）
snap_windows_to_dialogue = _snap_windows_to_dialogue


# 话语连接词：窗首句以此开头说明它的前因在被跳过的对白里（业主 2026-10-28 实锤：
# 「没有原因，就到所以了么」——句子完整性之外还有因果连贯性）
_DISCOURSE_CONNECTIVE_RE = re.compile(
    r"^(所以|因此|为此|但是|但|可是|不过|然而|原来|结果|于是|然后|难怪|就这样|这下)"
)
_OPENING_EXTEND_CAP_S = 12.0  # 前因回溯的单窗扩幅上限（防一路连到集头）


def extend_openings_over_connectives(
    timeline: list[TimelineSegment],
    material: MaterialByEpisode | None,
) -> list[TimelineSegment]:
    """窗首句以话语连接词开头时，向前扩窗把前因句包进来（因果接缝的剪辑版）。

    句子完整性（不切半）之外的第二层：两个被选窗之间跳过的对白若正好是下一窗
    首句的语义前提（「所以…」「原来…」），观众听得没头没脑。回溯沿台词链逐句
    前扩，遇到非连接词开头的句子即停；受前一窗止点与扩幅上限双重约束——
    无原料/无连接词/扩不动都安静保持原值（增强不是义务）。
    """
    if material is None or not timeline:
        return timeline
    by_episode: dict[str, list[int]] = {}
    for index, segment in enumerate(timeline):
        if segment.audio == "original" and str(segment.narration_id or "") != "cta-1":
            by_episode.setdefault(segment.episode_id, []).append(index)
    updated = list(timeline)
    for indices in by_episode.values():
        for position, index in enumerate(indices):
            segment = updated[index]
            entry = material.get(segment.episode_id)
            if entry is None or not entry.asr:
                continue
            prev_end = updated[indices[position - 1]].end if position > 0 else None
            lines = sorted(entry.asr, key=lambda seg: seg.start)
            inside = [
                line
                for line in lines
                if line.start >= segment.start - 1e-6 and line.end <= segment.end + 1e-6
            ]
            if not inside or not _DISCOURSE_CONNECTIVE_RE.match(inside[0].text.strip()):
                continue
            new_start = segment.start
            for line in reversed(lines):
                if line.end > segment.start - 1e-6:
                    continue  # 只回溯窗前的句子
                if prev_end is not None and line.end <= prev_end + 1e-6:
                    break  # 撞上一窗止点：让位保边界
                if segment.start - line.start > _OPENING_EXTEND_CAP_S:
                    break  # 扩幅上限
                if new_start - line.end > 2.0:
                    break  # 台词链断了（间隔超 2s）：不是同一番对话
                new_start = line.start
                if not _DISCOURSE_CONNECTIVE_RE.match(line.text.strip()):
                    break  # 非连接词开头的句子=前因本体：包进来即停
            if new_start < segment.start - 1e-6:
                updated[index] = segment.model_copy(
                    update={"start": round(new_start, 3)}
                )
    return updated


def _retract_unanswered_questions(
    timeline: list[TimelineSegment],
    material: MaterialByEpisode | None,
) -> list[TimelineSegment]:
    """去尾问（T1 质批）：窗尾切在悬念问句上、而答案在窗外=许诺不兑现，观众体感
    是「吊胃口吊得莫名其妙」。回答完整在窗内不处理；回答被切则退到问句前剪——
    宁可不问，不可问而不答。受最小窗长与前一窗止点约束，退不动保持原值。"""
    if material is None or not timeline:
        return timeline
    updated = list(timeline)
    min_len = _RAW_CLIP_MIN_S
    for indices in by_episode_originals(timeline).values():
        for position, index in enumerate(indices):
            segment = updated[index]
            entry = material.get(segment.episode_id)
            if entry is None or not entry.asr:
                continue
            lines = sorted(entry.asr, key=lambda seg: seg.start)
            inside = [
                line
                for line in lines
                if line.start >= segment.start - 1e-6 and line.end <= segment.end + 1e-6
            ]
            if not inside:
                continue
            last = inside[-1]
            if not last.text.strip().endswith(("？", "?")):
                continue  # 窗尾不是问句
            answer = next((line for line in lines if line.start >= last.end - 1e-6), None)
            if answer is None or answer.end <= segment.end + 1e-6:
                continue  # 答案完整在窗内（或没有答案）：问而不吊
            prev_end = updated[indices[position - 1]].end if position > 0 else None
            new_end = last.start
            if prev_end is not None and new_end - prev_end < min_len:
                continue  # 退到问前会把窗剪没：保持原值（连接词扩展已尽力）
            updated[index] = segment.model_copy(update={"end": round(new_end, 3)})
    return updated


def by_episode_originals(timeline: list[TimelineSegment]) -> dict[str, list[int]]:
    """原声窗（剔除 CTA 重播卡）按集分组的序号表——吸附/扩展/去尾问共用的骨架。"""
    grouped: dict[str, list[int]] = {}
    for index, segment in enumerate(timeline):
        if (
            segment.audio == "original"
            and str(segment.narration_id or "") != "cta-1"
        ):
            grouped.setdefault(segment.episode_id, []).append(index)
    return grouped


_DIALOGUE_CHAIN_GAP_S = 0.6  # 句间隙 ≤ 此值=同一番对话还在继续（去尾问同源口径）
_ENDING_CHAIN_CAP_S = 12.0  # 对话链延尾的单窗扩幅上限（与开头前因回溯对称）


def extend_endings_over_dialogue_chains(
    timeline: list[TimelineSegment],
    material: MaterialByEpisode | None,
) -> list[TimelineSegment]:
    """对话链完整（T1 字幕批同源纪律的窗尾版）：窗尾之后台词链还在继续
    （下一句 ≤0.6s 接上），成片在此切=话说一半换画面。沿台词链向后逐句
    延窗，直到某句之后出现 >0.6s 的真停顿（话说完了）为止；受下一窗止点
    与扩幅上限双重约束，延不动保持原值。首句进入窗内的 Chain 才延——
    窗尾本来就在停顿上的不处理。"""
    if material is None or not timeline:
        return timeline
    updated = list(timeline)
    for indices in by_episode_originals(timeline).values():
        for position, index in enumerate(indices):
            segment = updated[index]
            entry = material.get(segment.episode_id)
            if entry is None or not entry.asr:
                continue
            lines = sorted(entry.asr, key=lambda seg: seg.start)
            inside = [
                line
                for line in lines
                if line.start >= segment.start - 1e-6 and line.end <= segment.end + 1e-6
            ]
            if not inside:
                continue
            next_start = (
                updated[indices[position + 1]].start
                if position + 1 < len(indices)
                else None
            )
            fence = (
                min(next_start, segment.start + _ENDING_CHAIN_CAP_S)
                if next_start is not None
                else segment.start + _ENDING_CHAIN_CAP_S
            )
            new_end = segment.end
            last_end = inside[-1].end
            cursor_line = inside[-1]
            while True:
                following = [
                    line
                    for line in lines
                    if line.start > cursor_line.end + 1e-6
                    and line.end <= fence + 1e-6
                ]
                if not following:
                    break
                nxt = following[0]  # 窗外紧接着的下一句
                if nxt.start - last_end > _DIALOGUE_CHAIN_GAP_S:
                    break  # 台词链断了：话说完了
                if nxt.end > fence + 1e-6:
                    break  # 这句会越过栅栏/上限
                new_end = nxt.end
                last_end = nxt.end
                cursor_line = nxt
                nxt_after = [
                    line
                    for line in lines
                    if line.start > cursor_line.end + 1e-6 and line.end <= fence + 1e-6
                ]
                if not nxt_after or nxt_after[0].start - cursor_line.end > _DIALOGUE_CHAIN_GAP_S:
                    break  # 这句之后是真停顿：话说完了
            if new_end > segment.end + 1e-6:
                updated[index] = segment.model_copy(
                    update={"end": round(new_end, 3)}
                )
    return updated
