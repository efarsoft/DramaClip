"""全片解说模式（原案 6.5）：全程旁白覆盖（"X 分钟看完"），原声压低至背景。
"""

from __future__ import annotations

from dramaclip.engines.narration.casting import EpisodeScene, episode_order, score_order
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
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
) -> PlanData:
    """全片解说编排：场景按叙事顺序全程覆盖，全部原声压低（ducked）。
    """
    ranked = sorted(scenes, key=score_order)[:_MAX_SCENES]
    picked = sorted(ranked, key=episode_order)
    if not picked:
        return PlanData(mode="full_narration", strategy=strategy, spine=spine)

    roles = roles_for("full_narration", len(picked))
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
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
    return PlanData(
        mode="full_narration",
        timeline=timeline,
        narration_texts=texts,
        strategy=strategy,
        spine=spine,
    )
