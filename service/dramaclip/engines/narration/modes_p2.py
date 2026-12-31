"""P2 模式编排（原案 6.10/6.11）：双人聊与主角视角。

2026-12-07 骨架重做（业主裁决「成片质量优先，时长不设限」）：

- **双人聊**旧实现按段序奇偶分配音色，A/B 各说各的四条固定模板，同一场景只给
  固定 10s、镜头一律 `ducked` 把原声整段丢弃——成片是两个 AI 平行独白，观众听
  不到剧里任何一句台词。现在改为「证据 + 反应」交替：每个冲突峰先放一句原声
  （锚到该场景最强台词的 span，段长跟句长收缩），紧接着由 A（没看过的人）或 B
  （看过的人）对着这句话说；B 必须回应 A 的上一问，A 只负责问和追问。
- **主角视角**旧实现同样固定 10s 不看台词，且句长与情绪无关。现在段长跟场景
  长度走，情绪峰（score≥85）给足、过渡段收短，段间用游标推进保证不重叠。
- 两个模式都接受 `material`：拿不到台词表时降级为「整段旁白」（与旧行为一致），
  不会因为缺原料而炸——台词是增强，不是硬输入。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import casting
from dramaclip.engines.narration.casting import (
    EpisodeScene,
    MaterialByEpisode,
    episode_order,
    score_order,
)
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.story_contract import closing_brief

# 槽位 brief 具名（B 批模式配置化）：登记表按名字取默认值；编排器读值走
# `llm_prompts.current_text(settings, key)`，不直抄常量。
DUAL_OPEN_BRIEF = (
    "开场：以没看过的人的身份抛一个真问题（这女的图什么 / 她为什么还回去），"
    "只问不解释剧情，一句话把观众也按进同一个疑问里"
)
DUAL_RESPOND_BRIEF = (
    "回应：先用一句口语直接回答上一条 A 的那个问题（谁对谁做了什么，只讲这一问需要的事实），"
    "再带一句真实情绪；不许堆剧情年表、不许另起话题、不许复述原声台词。"
    "句子短到能一口气说出来，信息太多就取舍或留到下一轮，不要把前因后果一次性念完"
)
DUAL_PROBE_BRIEF = (
    "追问：以没看过的人的身份顺着刚才那句追问一句（那你怎么办 / 她为什么还忍），"
    "一句带情绪的短句，不给答案"
)
DUAL_CTA_BRIEF = closing_brief(
    "只给这一问的情绪定论或钩子，不回溯完整案情、不重述人物关系",
    ban="不点名平台、不喊关注；语气是跟朋友安利，不是播报",
)
MONO_OPEN_BRIEF = (
    "第一人称开场：必须是主角自己的「我」在说话（可以对观众说「你」，"
    "但不能把主角称作「你」，也不要用「当你…」代替主角的「我」），"
    "一句话抛出此刻的处境与误判，不许交代前情"
)
MONO_CLIMAX_BRIEF = "第一人称高潮：这一刻主角想明白了什么，短促、带情绪，一句话砸下去"
MONO_PUSH_BRIEF = "第一人称推进：承接上一句的情绪，讲忍让如何一点点失效，不许跳段"
MONO_CTA_BRIEF = closing_brief(
    "第一人称收尾，态度反转落定，留一个没说完的缺口",
    ban="禁止关注/点赞/收藏",
)

_VOICE_A = "zh-CN-YunxiNeural"  # A：替观众问的人（没看过）
_VOICE_B = "zh-CN-XiaoyiNeural"  # B：讲剧的人（看过）
# 以下为**成本参数**默认值（控制 LLM/TTS 次数与单段画面开销），不是质量/失败判据：
# 成片质量优先于时长，可在 settings 用 narration.cost.* 调大调小；非法值回落默认。
_MAX_SCENES = 5
_TALK_MIN_S = 4.0  # 旁白窗下限：低于 4s 一句 30 字的话必然溢出
_TALK_MAX_S = 10.0  # 旁白窗上限：与旧实现单段 10s 同口径
_RAW_MAX_S = 5.0  # 「证据」原声只放一句，不做整段放映
_RAW_MIN_S = casting.SCENE_WINDOW_MIN_S  # 2.0：短于此的原声在竖屏上只是闪一下


def _cost_float(
    settings: dict[str, str] | None, key: str, default: float, *, allow_zero: bool = True
) -> float:
    """读一个成本参数（秒/条数）；缺省或非法回落默认，绝不当质量判据。"""
    raw = str((settings or {}).get(key) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if not math.isfinite(value):
        return default
    if value < 0 or (value == 0 and not allow_zero):
        return default
    return value


def _cost_int(settings: dict[str, str] | None, key: str, default: int) -> int:
    raw = str((settings or {}).get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default

ROLE_A = "A｜替观众问（没看过这部剧）"
ROLE_B = "B｜讲剧的人（看过全集）"


def _pick(
    scenes: list[EpisodeScene], settings: dict[str, str] | None = None
) -> list[EpisodeScene]:
    max_scenes = _cost_int(settings, "narration.cost.dual_max_scenes", _MAX_SCENES)
    ranked = sorted(scenes, key=score_order)[:max_scenes]
    return sorted(ranked, key=episode_order)


@dataclass
class _Beat:
    """一个冲突峰的两个窗口：先说证据（原声），再说话（旁白）。"""

    scene: EpisodeScene
    raw: tuple[float, float] | None = None
    talk: tuple[float, float] | None = None


def _beats(
    scenes: list[EpisodeScene],
    material: MaterialByEpisode | None,
    settings: dict[str, str] | None = None,
) -> list[_Beat]:
    """把场景摊成「原声窗 + 旁白窗」，用集内游标保证不重叠、不越界。

    同一集里前一个峰的原声已经吃掉的时间，后一个峰不能再放一遍——短剧一集常有
    两三个峰挤在相邻镜头里，不推游标就会看到画面往回跳。
    """
    talk_min_s = _cost_float(
        settings, "narration.cost.talk_min_s", _TALK_MIN_S, allow_zero=False
    )
    talk_max_s = _cost_float(settings, "narration.cost.talk_max_s", _TALK_MAX_S)
    if talk_max_s < talk_min_s:
        talk_max_s = _TALK_MAX_S
    raw_max_s = _cost_float(settings, "narration.cost.raw_max_s", _RAW_MAX_S)
    cursors: dict[str, float] = {}
    out: list[_Beat] = []
    for scene in _pick(scenes, settings):
        cursor = cursors.get(scene.episode_id, scene.start)
        start = max(scene.start, cursor)
        if start >= scene.end - 1.0:
            continue
        beat = _Beat(scene=scene)
        span = casting.strongest_span_of(material, scene)
        if span is not None:
            length = min(
                casting.fit_scene_window(scene.end - scene.start, span), raw_max_s
            )
            raw_start, raw_end = casting.scene_window_on_span(scene, span, length)
            raw_start = max(raw_start, start)
            if raw_end - raw_start >= _RAW_MIN_S:
                beat.raw = (round(raw_start, 3), round(raw_end, 3))
                start = raw_end
        talk_len = min(max(scene.end - start, talk_min_s), talk_max_s)
        beat.talk = (round(start, 3), round(start + talk_len, 3))
        cursors[scene.episode_id] = start + talk_len
        out.append(beat)
    return out


def _talk_slots(
    count: int, settings: dict[str, str] | None = None
) -> list[tuple[str, str, str]]:
    """按旁白条数定角色：(voice, role, brief)。首条恒为 A 开场，末条恒为 B 收尾。

    角色跟着**功能**走而不是跟着段序走：中间段无论被跳过多少个峰，奇数位是 B
    讲义、偶数位是 A 追问，A/B 之间始终是「一问一答」的关系。
    """
    slots: list[tuple[str, str, str]] = []
    for index in range(count):
        if index == 0:
            slots.append(
                (
                    _VOICE_A,
                    ROLE_A,
                    llm_prompts.current_text(settings or {}, "brief.dual_open"),
                )
            )
        elif index == count - 1:
            slots.append(
                (
                    _VOICE_B,
                    ROLE_B,
                    llm_prompts.current_text(settings or {}, "brief.cta_dual"),
                )
            )
        elif index % 2 == 1:
            slots.append(
                (
                    _VOICE_B,
                    ROLE_B,
                    llm_prompts.current_text(settings or {}, "brief.dual_respond"),
                )
            )
        else:
            slots.append(
                (
                    _VOICE_A,
                    ROLE_A,
                    llm_prompts.current_text(settings or {}, "brief.dual_probe"),
                )
            )
    return slots


def build_dual_host(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    settings: dict[str, str] | None = None,
) -> PlanData:
    """双人聊：A 替观众问、B 讲给 A 听，每个冲突峰先放一句原声作证据。"""
    beats = _beats(scenes, material, settings)
    if not beats:
        return PlanData(mode="dual_host_chat", strategy=strategy)

    talk_beats = [beat for beat in beats if beat.talk is not None]
    slots = _talk_slots(len(talk_beats), settings)

    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    talk_index = 0
    for beat in beats:
        if beat.raw is not None:
            timeline.append(
                TimelineSegment(
                    episode_id=beat.scene.episode_id,
                    start=beat.raw[0],
                    end=beat.raw[1],
                    # 无 narration_id：证据段是纯画面，不给它挂旁白槽位
                    audio="original",
                )
            )
        if beat.talk is None:
            continue
        voice, role, brief = slots[talk_index]
        slot_id = f"dual-{talk_index + 1}"
        timeline.append(
            TimelineSegment(
                episode_id=beat.scene.episode_id,
                start=beat.talk[0],
                end=beat.talk[1],
                # ducked：原声压到背景，让对话可听但仍能听见剧里的动静
                audio="ducked",
                narration_id=slot_id,
            )
        )
        texts.append(NarrationText(id=slot_id, brief=brief, role=role, voice=voice))
        talk_index += 1
    return PlanData(
        mode="dual_host_chat", timeline=timeline, narration_texts=texts, strategy=strategy
    )


def build_monologue(
    scenes: list[EpisodeScene],
    strategy: StrategySpec,
    material: MaterialByEpisode | None = None,
    settings: dict[str, str] | None = None,
) -> PlanData:
    """主角视角：第一人称心声贯穿，段长跟场景走，情绪峰给足、过渡段收短。"""
    beats = _beats(scenes, material, settings)
    if not beats:
        return PlanData(mode="inner_monologue", strategy=strategy)

    count = len(beats)
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    for index, beat in enumerate(beats):
        if beat.talk is None:
            continue
        slot_id = f"mono-{index + 1}"
        if index == 0:
            brief = llm_prompts.current_text(settings or {}, "brief.mono_open")
        elif index == count - 1:
            # 独白收尾同样走两句制：留缺口 + 导看动作单独成句（文案只有一份）。
            brief = llm_prompts.current_text(settings or {}, "brief.cta_mono")
        elif beat.scene.score >= 85:
            brief = llm_prompts.current_text(settings or {}, "brief.mono_climax")
        else:
            brief = llm_prompts.current_text(settings or {}, "brief.mono_push")
        timeline.append(
            TimelineSegment(
                episode_id=beat.scene.episode_id,
                start=beat.talk[0],
                end=beat.talk[1],
                audio="narration",
                narration_id=slot_id,
            )
        )
        texts.append(
            NarrationText(
                id=slot_id, brief=brief, role="主角本人（第一人称）", voice=_VOICE_A
            )
        )
    return PlanData(
        mode="inner_monologue", timeline=timeline, narration_texts=texts, strategy=strategy
    )
