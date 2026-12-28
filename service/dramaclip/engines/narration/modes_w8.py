"""全片解说模式（原案 6.5）：全程旁白覆盖（"X 分钟看完"），原声压低至背景。
"""

from __future__ import annotations

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import casting
from dramaclip.engines.narration.casting import EpisodeScene, episode_order, score_order
from dramaclip.engines.narration.models import (
    KeyDialogueWindow,
    NarrationText,
    PlanData,
    SceneCandidate,
    StorySpine,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.story_contract import ROLE_BRIEF_KEYS, roles_for

# 成本参数默认值（控制 TTS 次数与单场景画面开销），不是质量/失败判据：
# 可在 settings 用 narration.cost.full_max_scenes 调整，非法值回落默认。
_MAX_SCENES = 8           # 旁白段数默认上限（TTS 次数成本参数）
_FULL_SCENE_S = 10.0      # 单场景基准时长（TTS 回填前）


def _max_scenes(settings: dict[str, str] | None) -> int:
    raw = str((settings or {}).get("narration.cost.full_max_scenes") or "").strip()
    if not raw:
        return _MAX_SCENES
    try:
        value = int(raw)
    except ValueError:
        return _MAX_SCENES
    return value if value > 0 else _MAX_SCENES


def build_full(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    spine: StorySpine | None = None,
    source_durations: dict[str, float] | None = None,
    settings: dict[str, str] | None = None,
    material: casting.MaterialByEpisode | None = None,
) -> PlanData:
    """全片解说编排：场景按叙事顺序全程覆盖，全部原声压低（ducked）。

    TTS 实测前只存候选窗：原 10 秒基准窗、完整场景窗、以及邻接场景之间的
    连续素材区。实测时长到手后由布局层选窗，不在这里按估算秒数砍故事。

    `material` 可选：给到时用 `strongest_span_of` 算每槽场景的最强 ASR span 作
    关键台词窗（导出侧据此把该段原声床抬到关键档）；缺它不报错，只是全部走
    普通档。
    """
    ranked = sorted(scenes, key=score_order)[:_max_scenes(settings)]
    picked = sorted(ranked, key=episode_order)
    if not picked:
        return PlanData(mode="full_narration", strategy=strategy, spine=spine)

    roles = roles_for("full_narration", len(picked))
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    candidates: list[SceneCandidate] = []
    key_windows: list[KeyDialogueWindow] = []
    for index, scene in enumerate(picked):
        slot_id = f"full-{index + 1}"
        end = round(min(scene.start + _FULL_SCENE_S, scene.end), 3)
        timeline.append(
            TimelineSegment(
                episode_id=scene.episode_id,
                start=round(scene.start, 3),
                end=end,
                audio="ducked",
                narration_id=slot_id,
            )
        )
        span = casting.strongest_span_of(material, scene)
        if span is not None:
            key_windows.append(
                KeyDialogueWindow(
                    slot_id=slot_id,
                    episode_id=scene.episode_id,
                    start=round(float(span[0]), 3),
                    end=round(float(span[1]), 3),
                )
            )
        role = roles[index]
        texts.append(
            NarrationText(
                id=slot_id,
                role=role,
                # 角色档 brief 走提示词登记表（B 批）：用户的覆盖生效
                brief=llm_prompts.current_text(settings or {}, ROLE_BRIEF_KEYS[role]),
            )
        )
        bounds: list[tuple[float, float, int]] = [
            (round(scene.start, 3), end, 0),
            (round(scene.start, 3), round(scene.end, 3), 1),
        ]
        previous = picked[index - 1] if index > 0 else None
        following = picked[index + 1] if index + 1 < len(picked) else None
        lower = previous.end if previous and previous.episode_id == scene.episode_id else 0.0
        source_limit = (source_durations or {}).get(scene.episode_id, 0.0)
        upper = (
            following.start
            if following and following.episode_id == scene.episode_id
            else source_limit or scene.end
        )
        if upper > lower:
            bounds.append((round(lower, 3), round(upper, 3), 2))
        # 本集没被任何原声窗占用的画面（2026-12-08 裁决）：文案长度由 TTS 定，
        # 画面按需要去挑，不该被「场景之间那点空隙」钉死。放在最低优先级——
        # 只有贴着本槽的空隙都放不下时才用它。
        if source_limit:
            occupied = [
                (float(item.start), float(item.end))
                for item in picked
                if item.episode_id == scene.episode_id
            ]
            bounds.extend(
                (start, stop, 3)
                for start, stop in casting.free_windows(occupied, source_limit)
            )
            # 最后兜底：整集都能用（2026-12-08 业主裁决「再也不弃段」）。
            # full 模式的时间轴只有旁白段、原片全程铺底、原声本来压成背景
            # （`audio="ducked"`），所以旁白盖哪一段画面都不会丢台词——真正要守的
            # 只有「两段旁白不许占同一段画面」（由布局游标保证）。前面四档挤不下时
            # 允许在全集里找位置，排序仍优先贴本槽场景（score 第三键）。
            if source_limit > _FULL_SCENE_S:
                bounds.append((0.0, round(source_limit, 3), 4))
        seen: set[tuple[float, float]] = set()
        for start, stop, priority in bounds:
            if stop <= start or (start, stop) in seen:
                continue
            seen.add((start, stop))
            candidates.append(
                SceneCandidate(
                    episode_id=scene.episode_id,
                    start=start,
                    end=stop,
                    slot_id=slot_id,
                    order=index,
                    priority=priority,
                )
            )
    return PlanData(
        mode="full_narration",
        timeline=timeline,
        narration_texts=texts,
        strategy=strategy,
        spine=spine,
        scene_pool=candidates,
        key_dialogue_windows=key_windows,
    )
