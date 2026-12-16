"""长剧情模式（2026-12-07 新增，补位「转化型素材」）：连放几集，看到一半就想追全集。

与「原声直出」的分界：原声直出是**单集**按时间序连播，观众看到的是一个片段；
长剧情是**连续多集**的窗口，一集接一集往下走，中途不回到上一集。它卖的不是某
一句台词多狠，而是「停不下来」。

每集开头压一句导语（5s，原声压低），把上一集之后的局面交代清楚——连播最怕的是
观众在第二集开头不知道演到哪了。正文只放该集冲突峰的原声，不做整集铺放：没冲突
的过场是长剧情最贵的垃圾时间（业主 2026-12-07「时长不设限」不等于「可以不精」）。

窗口本身由 `flows.narration._binge_variants` 选（K 条 = K 个互不重叠的连续集窗口），
这里只负责把选定的窗口编排成时间轴。
"""

from __future__ import annotations

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import casting
from dramaclip.engines.narration.casting import EpisodeScene, MaterialByEpisode
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    StrategySpec,
    TimelineSegment,
)

#: 一条方案最多连几集。3 集 ≈ 2~3 分钟，再长完播撑不住，且窗口太宽会挤掉
#: 后面的窗口（互不重叠约束下 K 条会凑不满）。
MAX_EPISODES_PER_PLAN = 3
#: 每集最多放几个冲突峰。取「最强 5 峰」而不是「集内全部」：一集常有十几个场景，
#: 全放就是整集铺放，连播失去节奏。
PEAKS_PER_EPISODE = 5
#: 导语窗：5s 约 22 字，够说清「上一集之后到什么局面」。
INTRO_S = 5.0
#: 单个原声峰的上限（与 A3 收缩口径同量级），下限沿用 casting 的两秒线。
PEAK_MAX_S = 8.0

_VOICE_INTRO = "zh-CN-YunxiNeural"

# 槽位 brief 具名（B 批模式配置化）：提示词登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`，不直抄常量。
LONG_INTRO_FIRST_BRIEF = (
    "开场导语：一句话点出这一集最狠的一步（谁对谁做了什么），"
    "让没看上一集的人也知道现在到哪一步；不点评、不复述台词"
)
LONG_INTRO_NEXT_BRIEF = "承接导语：一句话交代上一集之后局面怎么变了，再说这一集最狠的一步"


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
        (number, sorted(items, key=lambda s: (s.start, s.scene_index)))
        for number, items in sorted(buckets.items())
    ]


def build_long_story(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    episode_numbers: list[int] | None = None,
    settings: dict[str, str] | None = None,
) -> PlanData:
    """连续多集窗口：每集一句导语 + 该集最强若干个原声峰。"""
    groups = _episode_groups(scenes, episode_numbers)[:MAX_EPISODES_PER_PLAN]
    if not groups:
        return PlanData(mode="long_story", strategy=strategy)

    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    for position, (number, episode_scenes) in enumerate(groups):
        peaks = sorted(
            sorted(episode_scenes, key=casting.score_order)[:PEAKS_PER_EPISODE],
            key=lambda s: (s.start, s.scene_index),
        )
        if not peaks:
            continue
        first = peaks[0]
        intro_id = f"long{number}-intro"
        intro_start = round(first.start, 3)
        intro_end = round(min(first.start + INTRO_S, first.end), 3)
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
            length = min(casting.fit_scene_window(scene.end - start, span), PEAK_MAX_S)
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
    return PlanData(
        mode="long_story", timeline=timeline, narration_texts=texts, strategy=strategy
    )
