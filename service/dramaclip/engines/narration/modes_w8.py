"""全片解说模式（原案 6.5）：全程旁白覆盖（"X 分钟看完"），原声压低至背景。
"""

from __future__ import annotations

from dramaclip.engines.narration.casting import EpisodeScene, episode_order, score_order
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    StorySpine,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.story_contract import ROLE_BRIEFS, roles_for

_MAX_SCENES = 8           # 旁白段数上限（TTS 次数约束）
_FULL_SCENE_S = 10.0      # 单场景基准时长（TTS 回填前）


def build_full(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    spine: StorySpine | None = None,
    source_durations: dict[str, float] | None = None,
) -> PlanData:
    """全片解说编排：场景按叙事顺序全程覆盖，全部原声压低（ducked）。

    TTS 实测前只存候选窗：原 10 秒基准窗、完整场景窗、以及邻接场景之间的
    连续素材区。实测时长到手后由布局层选窗，不在这里按估算秒数砍故事。
    """
    ranked = sorted(scenes, key=score_order)[:_MAX_SCENES]
    picked = sorted(ranked, key=episode_order)
    if not picked:
        return PlanData(mode="full_narration", strategy=strategy, spine=spine)

    roles = roles_for("full_narration", len(picked))
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    candidates: list[SceneCandidate] = []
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
        role = roles[index]
        texts.append(
            NarrationText(
                id=slot_id,
                role=role,
                brief=ROLE_BRIEFS[role],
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
    )
