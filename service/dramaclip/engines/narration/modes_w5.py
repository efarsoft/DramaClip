"""W5 模式编排：交叉解说（原案 6.3）与超短悬念版（原案 6.9）。
"""

from __future__ import annotations

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import feasibility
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
from dramaclip.engines.narration.story_contract import (
    ROLE_BRIEF_KEYS,
    closing_brief,
    roles_for,
)

_HOOK_TTS_FALLBACK_S = 4.0  # TTS 时长回填前的保守估算

# 超短钩子的画面预算（2026-10-06 业主裁决「保障素材时长，不裁」）：钩子/CTA 的
# 文案在规划期还没生成，窗口按预算预留整段画面；文案实测比预算长时由回填的
# 「起点前伸」吸收，短则硬切进下一拍——已选素材一秒不裁、一秒不重播。
_HOOK_BUDGET_S = 30.0  # ≈90 字 @ IndexTTS 实测 ~3 字/秒（真机 61 字 ≈ 20s）
_CTA_BUDGET_S = 15.0  # CTA 是公式句（真机 25 字 ≈ 8s），留 ~1.9× 余量
# 候选池深度：出片时按实测旁白时长从池里做最终选景（业主裁决「先出语音、再选画面」）
_ULTRA_POOL_SIZE = 6
# 节拍吸附后的段长下限（B9）；与 A3 收缩下限同口径（casting.SCENE_WINDOW_MIN_S）。
_SNAP_MIN_LEN_S = 2.0


# 槽位 brief 具名（B 批模式配置化）：登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`，不直抄常量。
CROSS_BRIDGE_BRIEF = "原声片段之间的串联：承接上一幕，可用一句内反差点透两幕落差，给下一幕留半句钩"
ULTRA_HOOK_BRIEF = (
    "开场钩子（画面可能从候选池换景，别写只属于某一镜的镜头时序细节）："
    "把最炸的反差放在第一句且写进同一句里"
    "（「全城最怂的会计，却是黑帮最怕的杀手」式一句内对撞；"
    "身份错位/生死局/具体数字冲击，如「花几百万两杀妻」），"
    "随后每一句都把冲突往前推一层——句句有信息增量，"
    "禁止背景铺垫、概括性形容与同一句式复读；讲到冲突完全立住为止"
)
ULTRA_CTA_BRIEF = closing_brief(
    "撕开新的缺口（绝不剧透最大反转），缺口可升级为「代价式」——"
    "暗示现在退出的损失（不看完你都会惦记），禁止编造不存在的情节",
    ban="禁止空喊关注/点赞/收藏",
)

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


def build_ultra_short(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    source_durations: dict[str, float] | None = None,
    settings: dict[str, str] | None = None,
) -> PlanData:
    """超短悬念版：钩子旁白 → 最高冲突原声画面 → 收尾引导（时长由内容讲完为止，不设上限）。

    `material`（B9）只为节拍吸附而来，可选，降级同 `build_cross`。冲突窗口
    end=起点+8s 是任意点，有拍点就吸附；钩子/CTA 是旁白段，段长由 TTS 实测回填。

    三拍互不重叠、已选素材全保留（2026-10-06 业主裁决「保障素材时长，不裁」）：
    - 钩子压在冲突场景**之前**的素材上，尾锚在场景开头——讲完正好进正片；
    - 冲突原声拍原地不动：音画同源，挪了就对不上口型；
    - CTA 排在原声拍之后，按公式句长度预算预留画面。
    文案实测比预算长时由回填的「起点前伸」吸收，短则留硬切空隙，素材一秒不裁。

    `source_durations` 提供时做**可行性选景**：按分值序取第一个「场景前放得下
    钩子预算、集尾放得下 CTA 预算」的场景；全都放不下时退回最高分场景——
    回填守卫会给出如实的失败原因，不静默出坏片。
    """
    if not scenes:
        return PlanData(mode="ultra_short_hook", strategy=strategy)
    # `min(score_order)` 而不是 `max(key=score)`：后者在同分时取**输入顺序**的第一个，
    # 而输入顺序来自 episodes_repo.list_by_project，没有契约（活库实测 333 个场景只有
    # 19 个不同分值）。score_order 已带 (集号, 起点, scene_index) 三个次键。
    ranked = sorted(scenes, key=score_order)
    if material is not None:
        voiced = [scene for scene in ranked if has_dialogue(material, scene)]
        if voiced:  # 唯一的冲突拍不能是无声动作戏；全哑才回退全候选
            ranked = voiced

    def _conflict_window(scene: EpisodeScene) -> tuple[float, float]:
        """场景 → 冲突窗（最强台词 span 收缩 + 节拍吸附）。布局与候选池共用一处真相。"""
        span = fit_scene_window(scene.end - scene.start, strongest_span_of(material, scene))
        raw_start, raw_end = scene_window_on_span(
            scene, strongest_span_of(material, scene), span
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
        return start, end

    best = next(
        (
            scene
            for scene in ranked
            if source_durations is not None
            and scene.start >= _HOOK_BUDGET_S
            and source_durations.get(scene.episode_id, 0.0)
            >= scene.end + _CTA_BUDGET_S
        ),
        ranked[0],
    )
    conflict_start, conflict_end = _conflict_window(best)
    # 时长左移（2026-12-23 体检 P1）：写稿前把「可用画面最多约 X 秒（约 Y 字）」作为
    # 软目标交给编剧（进写稿提示，不进用户可见 brief）。只给强结构槽位——钩子尾锚
    # 冲突窗开头、CTA 接在窗后，几何最硬；长解说仍按实测音频挑画面。
    best_limit = (source_durations or {}).get(best.episode_id, 0.0)
    hook_pace = (
        feasibility.budget_note(max(conflict_start, 0.0)) if best_limit > 0 else ""
    )
    cta_pace = (
        feasibility.budget_note(max(best_limit - conflict_end, 0.0))
        if best_limit > 0
        else ""
    )
    # 吸引力是唯一标准（业主裁决：时长让位，不为短而短）——brief 只描述要达成
    # 的效果，不设字数锚。爆款节奏锚（抖音/快手公开复盘）：0-3s 生死线上第一句
    # 必须是身份反差/生死/数字冲击；4-8s 冲突递进；结尾撕新缺口不剧透最大反转。
    # 讲到「非点进去看不可」为止，长一点比薄一点强一百倍（薄 = 6 秒残件，实测）。
    texts = [
        NarrationText(
            id="hook-1",
            brief=llm_prompts.current_text(settings or {}, "brief.hook_ultra"),
            pace_note=hook_pace,
        ),
        NarrationText(
            id="cta-1",
            brief=llm_prompts.current_text(settings or {}, "brief.cta_ultra"),
            pace_note=cta_pace,
        ),
    ]
    timeline = [
        TimelineSegment(
            episode_id=best.episode_id,
            # 钩子尾锚在冲突场景开头：文案实测比预算长→回填起点前伸，短→硬切进正片。
            # 场景贴着集头、前面凑不出最小铺垫时退回旧占位形状（可行性选景会在
            # 有集时长时避开这种场景，这里是无时长兜底）。
            start=(
                round(conflict_start - _HOOK_BUDGET_S, 3)
                # 门槛=能否容纳整段预算：4s 门槛会写出 conflict_start-30 的负起点占位
                if conflict_start >= _HOOK_BUDGET_S
                else conflict_start
            ),
            end=(
                conflict_start
                if conflict_start >= _HOOK_TTS_FALLBACK_S
                else round(conflict_start + _HOOK_TTS_FALLBACK_S, 3)
            ),
            audio="narration",
            narration_id=texts[0].id,
        ),
        TimelineSegment(
            episode_id=best.episode_id,
            start=conflict_start,
            end=conflict_end,
            audio="original",
        ),
        TimelineSegment(
            episode_id=best.episode_id,
            start=conflict_end,
            end=round(conflict_end + _CTA_BUDGET_S, 3),
            audio="narration",
            narration_id=texts[1].id,
        ),
    ]
    # 候选池 = 分值序前 N 个场景的冲突窗（含已选那个）：出片时 TTS 实测旁白时长
    # 到手，布局阶段从这里挑第一个放得下的——「先出语音、再选画面」（业主裁决）。
    pool_scenes = ranked[:_ULTRA_POOL_SIZE]
    return PlanData(
        mode="ultra_short_hook",
        timeline=timeline,
        narration_texts=texts,
        strategy=strategy,
        scene_pool=[
            SceneCandidate(episode_id=scene.episode_id, start=start, end=end)
            for scene, (start, end) in (
                (scene, _conflict_window(scene)) for scene in pool_scenes
            )
        ],
    )
