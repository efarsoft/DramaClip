"""W5 模式编排：交叉解说（原案 6.3）。

超短悬念版（原案 6.9）2026-12-28 并入剧情解说的出片模板卡「单冲突高密版」，
三拍几何与 30s/15s 预算已删除；旧方案行仍可读可渲染（兼容期，禁止新建）。
"""

from __future__ import annotations

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration.beat_align import snap_window_end
from dramaclip.engines.narration.casting import (
    EpisodeScene,
    MaterialByEpisode,
    beats_of,
    episode_order,
    fit_scene_window,
    free_windows,
    has_dialogue,
    scene_window_on_span,
    score_order,
    strongest_span_of,
)
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.story_contract import ROLE_BRIEF_KEYS, roles_for

_HOOK_TTS_FALLBACK_S = 4.0  # TTS 时长回填前的保守估算

# 节拍吸附后的段长下限（B9）；与 A3 收缩下限同口径（casting.SCENE_WINDOW_MIN_S）。
_SNAP_MIN_LEN_S = 2.0


# 槽位 brief 具名（B 批模式配置化）：登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`，不直抄常量。
CROSS_BRIDGE_BRIEF = "原声片段之间的串联：承接上一幕，可用一句内反差点透两幕落差，给下一幕留半句钩"
_BRIDGE_MIN_GAP_S = 0.5  # 零空隙桥不设位的门槛：空隙不足 0.5s 结构上无旁白容身之处
_SOURCE_FIT_TOL_S = 0.05  # 与原声窗的容差，与 layout/scene_selection 同口径


def _cross_slots(
    texts: list[NarrationText], settings: dict[str, str] | None = None
) -> list[NarrationText]:
    """交叉槽也按叙事功能分工：第一屏定人、中段推进、末尾留悬念/CTA。

    原声已经承担大量剧情，旁白槽仍是“导看”的节拍，不能只做通用串联。角色只
    给方向，不新增句式；收尾槽沿用既有三段式 brief，不叠一份同义职责。
    角色档 brief 走提示词登记表（B 批）：用户的覆盖生效。
    """
    roles = roles_for("cross_narration", len(texts))
    slots: list[NarrationText] = []
    effective = settings or {}
    for text, role in zip(texts, roles, strict=True):
        if role == "收尾引导":
            brief = text.brief
        else:
            role_brief = llm_prompts.current_text(effective, ROLE_BRIEF_KEYS[role])
            brief = f"{role_brief}；{text.brief}"
        slots.append(text.model_copy(update={"role": role, "brief": brief}))
    return slots


def _cross_candidates(
    originals: list[TimelineSegment],
    bridges: list[tuple[str, int, int | None]],
    source_durations: dict[str, float] | None,
) -> list[SceneCandidate]:
    """为每个桥位生成同转场候选空隙；没有源长时保留旧布局兜底。"""
    if source_durations is None:
        return []
    candidates: list[SceneCandidate] = []
    for slot, previous_index, next_index in bridges:
        if next_index is None:
            last = originals[-1]
            limit = source_durations.get(last.episode_id, 0.0)
            if limit > last.end:
                candidates.append(
                    SceneCandidate(
                        episode_id=last.episode_id,
                        start=round(last.end, 3),
                        end=round(limit, 3),
                        slot_id=slot,
                        order=len(originals),
                        align="left",
                    )
                )
            continue
        previous = originals[previous_index]
        following = originals[next_index]
        floor = previous.end if previous.episode_id == following.episode_id else 0.0
        if following.start - floor >= _BRIDGE_MIN_GAP_S:
            candidates.append(
                SceneCandidate(
                    episode_id=following.episode_id,
                    start=round(floor, 3),
                    end=round(following.start, 3),
                    slot_id=slot,
                    order=next_index,
                )
            )
        for later_index in range(next_index + 1, len(originals)):
            later = originals[later_index]
            if later.episode_id != following.episode_id:
                continue
            gap_floor = originals[later_index - 1].end
            if later.start - gap_floor < _BRIDGE_MIN_GAP_S:
                continue
            candidates.append(
                SceneCandidate(
                    episode_id=later.episode_id,
                    start=round(gap_floor, 3),
                    end=round(later.start, 3),
                    slot_id=slot,
                    order=later_index,
                    priority=later_index - next_index,
                )
            )
    _append_free_windows(candidates, originals, bridges, source_durations)
    return candidates


_FREE_WINDOW_MIN_S = 2.0
_FREE_PRIORITY_BASE = 5
def _append_free_windows(
    candidates: list[SceneCandidate],
    originals: list[TimelineSegment],
    bridges: list[tuple[str, int, int | None]],
    source_durations: dict[str, float],
) -> None:
    """先把一集里剩下没被原声占用的画面也放进候选池。

    2026-12-08 业主裁决「不要限制字数，依据实际音频时长挑选画面」：旧池只收
    「两段原声之间的缝隙」，一集 80–117 秒里原声才占 40 秒，剩下一半画面明明
    空着却不进池，文案一长就只能收短。这里按集补「全集空闲区间」，优先级排在
    所有缝隙候选之后，仍然满足「不与原声重叠、order 单调」。
    """
    taken = {(c.slot_id, c.episode_id, round(c.start, 3), round(c.end, 3)) for c in candidates}
    by_episode: dict[str, list[tuple[int, TimelineSegment]]] = {}
    for index, segment in enumerate(originals):
        by_episode.setdefault(segment.episode_id, []).append((index, segment))

    for slot, _previous_index, next_index in bridges:
        episode_id = (
            originals[next_index].episode_id if next_index is not None else originals[-1].episode_id
        )
        entries = by_episode.get(episode_id, [])
        if not entries:
            continue
        occupied = [(segment.start, segment.end) for _index, segment in entries]
        for start, end in free_windows(
            occupied, source_durations.get(episode_id, 0.0), min_len=_FREE_WINDOW_MIN_S
        ):
            order = next(
                (
                    index
                    for index, segment in entries
                    if segment.start >= end - _SOURCE_FIT_TOL_S
                ),
                len(originals),
            )
            key = (slot, episode_id, round(start, 3), round(end, 3))
            if key in taken:
                continue
            taken.add(key)
            anchor = next_index if next_index is not None else len(originals)
            candidates.append(
                SceneCandidate(
                    episode_id=episode_id,
                    start=round(start, 3),
                    end=round(end, 3),
                    slot_id=slot,
                    order=order,
                    priority=_FREE_PRIORITY_BASE + abs(order - anchor),
                )
            )


def refresh_cross_candidates(
    plan: PlanData, source_durations: dict[str, float] | None
) -> PlanData:
    """台词句界吸附后重建 cross 候选池，保证空隙与最终原声窗一致。"""
    originals = [segment for segment in plan.timeline if segment.audio != "narration"]
    ordinal = {id(segment): index for index, segment in enumerate(originals)}
    bridges: list[tuple[str, int, int | None]] = []
    for index, segment in enumerate(plan.timeline):
        if segment.audio != "narration" or not segment.narration_id:
            continue
        previous = next(
            (
                ordinal[id(plan.timeline[position])]
                for position in range(index - 1, -1, -1)
                if plan.timeline[position].audio != "narration"
            ),
            -1,
        )
        following = next(
            (
                ordinal[id(plan.timeline[position])]
                for position in range(index + 1, len(plan.timeline))
                if plan.timeline[position].audio != "narration"
            ),
            None,
        )
        bridges.append((str(segment.narration_id), previous, following))
    return plan.model_copy(
        update={"scene_pool": _cross_candidates(originals, bridges, source_durations)}
    )


def build_cross(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    source_durations: dict[str, float] | None = None,
    settings: dict[str, str] | None = None,
) -> PlanData:
    """交叉解说：场景原声与旁白交替；旁白压住下一场景开头，承担串联与悬念。

    `material`（B9）只为节拍吸附而来，可选：不传 / 缺该集键 / beats 空时计划与
    之前逐字节一致。原声段 end=起点+8s 是任意点，有拍点就吸附；**旁白段不吸附**
    ——它的 end 是 TTS 实测回填前的占位（批次一逻辑），吸附它会被回填覆盖，
    没有意义。规划层吸附是意图点：导出层 jitter.safe_times 为避台词还可能再挪
    ±0.3s（台词保护 > 节拍，见 beat_align 模块 docstring）。
    """
    ranked = sorted(scenes, key=score_order)
    if material is not None:
        # 哑段过滤（2026-10-27 审计）：原声拍整段无声=观众看哑 8 秒；
        # 过滤后不足三条回退全候选（可用性优先，对齐 raw_clip 口径）。
        voiced = [scene for scene in ranked if has_dialogue(material, scene)]
        if len(voiced) >= 3:
            ranked = voiced
    picked = sorted(ranked[:6], key=episode_order)  # 取 top 6 按叙事顺序
    if not picked:
        return PlanData(mode="cross_narration", strategy=strategy)
    segments: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    bridges: list[tuple[str, int, int | None]] = []
    cursor: dict[str, float] = {}  # 每集已排到的源时间（镜像 _layout_cross 的空隙口径）
    for index, scene in enumerate(picked):
        # A3：原声窗长跟随该场景最强台词的 span（+呼吸尾垫，收进 [2,8]，
        # 不超场景边界；无台词保持 8s 满窗）。**吸附排在收缩之后**——见 casting.fit_scene_window。
        duration = fit_scene_window(
            scene.end - scene.start, strongest_span_of(material, scene)
        )
        raw_start, raw_end = scene_window_on_span(
            scene, strongest_span_of(material, scene), duration
        )
        start = round(raw_start, 3)
        end = round(
            snap_window_end(
                start,
                raw_end,
                beats_of(material, scene.episode_id),
                min_len=_SNAP_MIN_LEN_S,
            ),
            3,
        )
        segments.append(
            TimelineSegment(
                episode_id=scene.episode_id,
                start=start,
                end=end,
                audio="original",
            )
        )
        cursor[scene.episode_id] = end
        # 场景间插入旁白段（编排期只写占位窗；渲染期 _layout_cross 按实测把旁白
        # 收尾锚在**下一场景开头**、向前伸进场景间空隙——空隙画面是刚看过场景的
        # 延续帧，下一场景原声出场时是全新画面。2026-10-27 注释归真：本处注释曾写
        # 「锚当前场景尾部」，与渲染落位相反，以 _layout_cross 为准）
        narration_seconds = _HOOK_TTS_FALLBACK_S
        slot_id = f"cross-{index + 1}"
        bridge = llm_prompts.current_text(settings or {}, "brief.cross_bridge")
        emit_slot = True
        if index + 1 < len(picked):
            # 空隙只用来判断「这里有没有地方放旁白」，不进提示词、不换算字数。
            nxt = picked[index + 1]
            floor = cursor.get(nxt.episode_id, 0.0)
            gap = max(0.0, float(nxt.start) - floor)
            if gap < _BRIDGE_MIN_GAP_S:
                # 零空隙桥不设位：跨集跳进 0 起点的场景时结构上没有旁白容身之处，
                # 跳集因果由前后场景的画面序列自明，渲染期无桥可弃。
                emit_slot = False
            else:
                # 不把空隙秒数写进契约（2026-12-08 业主裁决：不限制字数，画面按配音
                # 实测时长挑选）。写秒数等于给模型一个「这槽只能写这么长」的心理上限，
                # 它就会删事实、拆句、写成电报体来凑；而画面本来就能按实测时长
                # 向前后扩窗、改锚到更大候选（layout_after_tts 的候选池）。
                bridge += (
                    "（画面按配音实测时长挑选、向前后扩窗，不受此刻空隙长短限制："
                    "这一幕该讲清楚的就讲清楚，别为凑画面删事实，也别注水）"
                )
            brief = bridge
        else:
            # 收尾两句制：文案只有一份（story_contract.closing_brief），这里不抄。
            # 原来三段式挤在一个槽里，模型只能连成「撂话别办，温手珠账怎算看全集」
            # 这种不成句的压缩句（抽检包 CTA 不成句 44/50）。
            brief = llm_prompts.current_text(settings or {}, "brief.cta_cross")
        if emit_slot:
            texts.append(NarrationText(id=slot_id, brief=brief))
            bridges.append((slot_id, index, index + 1 if index + 1 < len(picked) else None))
            # 桥段占位窗按渲染同口径（2026-10-27 提示词#2）：填词实据（区间内台词/画面轨）
            # 从这个窗切片——占位窗必须就是渲染期旁白实际压的画面，否则实据是对着别处
            # 做保证（改锚/跨集后尤其是别集画面）。渲染期 _layout_cross 把桥段收尾锚在
            # 下场景开头、向前伸进空隙、落位改章到锚点集；编排期同样 re-stamp 到锚点集、
            # 占位窗取整个空隙（末段桥接自己场景窗之后）。
            if index + 1 < len(picked):
                anchor_episode = nxt.episode_id
                win_start = round(cursor.get(anchor_episode, 0.0), 3)
                win_end = round(float(nxt.start), 3)
            else:
                anchor_episode = scene.episode_id
                # 末段桥接在**吸附后**的场景窗之后（cursor 持原声窗实尾，与渲染期
                # _gap_floor 用锚点窗同口径），不是场景原始边界
                win_start = round(cursor.get(scene.episode_id, float(scene.end)), 3)
                win_end = round(win_start + narration_seconds, 3)
            segments.append(
                TimelineSegment(
                    episode_id=anchor_episode,
                    start=win_start,
                    end=win_end,
                    audio="narration",
                    narration_id=slot_id,
                )
            )
    originals = [segment for segment in segments if segment.audio == "original"]
    return PlanData(
        mode="cross_narration", timeline=segments,
        narration_texts=_cross_slots(texts, settings), strategy=strategy,
        scene_pool=_cross_candidates(originals, bridges, source_durations),
    )


