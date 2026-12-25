"""解说管线：分析结果 → 规则编排（除剧情解说外的八模式）+ 剧本驱动装配 + TTS 合成回填。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import (
    mode_meta,
    modes,
    modes_p2,
    modes_p3,
    modes_w5,
    modes_w8,
    style_seed,
)
from dramaclip.engines.narration.casting import EpisodeScene, MaterialByEpisode
from dramaclip.engines.narration.conversion import structural_defects
from dramaclip.engines.narration.eta import EtaTracker, with_eta
from dramaclip.engines.narration.layout import _assert_within_source, fit_tail_windows
from dramaclip.engines.narration.models import (
    PAUSE_BREATH_MIN_GAP_S,
    PAUSE_BREATH_S,
    NarrationText,
    PlanData,
    RawClipOptions,
    Storyline,
    StorySpine,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.pace import estimate_duration

# 预合成实现已拆到 prewarm（0.2.8 W6，pipeline 顶到行棘轮）；此处重新导出，
# 调用方与测试仍按 `pipeline.presynthesize_plan_audio` 取用。
from dramaclip.engines.narration.prewarm import presynthesize_plan_audio as presynthesize_plan_audio
from dramaclip.engines.narration.scene_selection import layout_after_tts
from dramaclip.engines.narration.scriptwriter import Script
from dramaclip.engines.narration.story_contract import bind_contract
from dramaclip.engines.narration.synthesis import (
    _CACHE_MAX_BYTES,
    LogFn,
    _align_to_hook_slot,
    _assert_voiceable,
    _emit,
    _EnginePool,
    _evict_cache,
)
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.narration.transitions import apply as apply_transitions
from dramaclip.engines.narration.tts_scheduler import SlotRunner
from dramaclip.engines.semantic.models import HighlightSegment
from dramaclip.engines.tts import base as tts_base
from dramaclip.engines.tts import emotion
from dramaclip.engines.tts.factory import model_for_settings as model_for_tts_settings
from dramaclip.infra import compute_budget

# 标签默认值单源在 mode_meta（A 批模式配置化起）：用户改过名后，进 prompt 与
# 日志的名字跟合并视图走（mode_meta.merged_cards），这里的 DEFAULT_LABELS 只是
# 无覆盖时的默认。命名口径（2026-12-07 两轮裁决：模式名沿用业主用惯的旧名）
# 也随默认表移居 mode_meta。
MODE_LABELS = mode_meta.DEFAULT_LABELS

#: 已下线模式登记表：下线的模式从标签表与白名单里**删干净**，只在这里留名，
# 供 AI 模式推荐净化历史缓存（老项目的推荐缓存/方案行里可能还带着）。
# 2026-10-27 业主裁决高光混剪并入纯原片剪辑（raw_clip 单入口），2026-11-12
# 业主裁决完全清除（生成/渲染/消费分支全删，存量方案行由迁移 027 删除）。
# 2026-12-07 业主裁决字幕金句流完全下线（「它的差异化只是字幕换成金句」）：
# 编排器 modes_w9、PlanMode 枚举值、自检期望、协议类型一并删除，存量方案行
# 由迁移 033 删除。
RETIRED_MODES: frozenset[str] = frozenset({"subtitle_flow"})


def build_plan(
    mode: str,
    scenes: list[EpisodeScene],
    highlights: list[HighlightSegment],
    material: MaterialByEpisode,
    settings: dict[str, str],
    source_durations: dict[str, float] | None = None,
    spine: StorySpine | None = None,
    raw_options: RawClipOptions | None = None,
    history_spans: dict[str, list[tuple[float, float]]] | None = None,
    storyline: Storyline | None = None,
    promo_task: str = "",
) -> PlanData:
    """按模式生成编排方案（纯计算，不触 IO）。

    `source_durations`（{集 id: 源片秒数}）可选，供超短钩子做可行性选景——
    钩子/CTA 的画面预算要在规划期就知道放不放得下，不能等 TTS 实测才爆。
    """
    strategy = StrategySpec(platform="douyin")
    if raw_options is not None:
        strategy = strategy.model_copy(update={"raw": raw_options})

    def _finish(plan: PlanData) -> PlanData:
        # 原声窗台词句边界吸附全模式收口（业主 2026-10-27 策略：对话必须自然说完
        # 再转场）：装得下收进整句、撞邻窗退到句前/句后。raw_clip 系在各自 build
        # 内已吸过（幂等）；旁白占位窗由函数内跳过。
        # 集尾避让在吸附之前：先把越出集尾的旁白占位窗前移/截尾，再谈句界——顺序反了
        # 会让吸附把窗沿又推回集外。（S3，判据：跨集旁白窗数=0）
        tail_report: dict[str, int] = {}
        timeline = plan.timeline
        if source_durations:
            timeline, tail_report = fit_tail_windows(
                timeline, source_durations, allow_crossing=False
            )
            if tail_report.get("dropped"):
                _emit(
                    None,
                    f"{plan.mode} 集尾避让丢了 {tail_report['dropped']} 段旁白"
                    "（集尾连 1s 都让不出来）",
                    "warn",
                )
        plan = plan.model_copy(
            update={
                "timeline": modes.snap_windows_to_dialogue(timeline, material),
                "spine": spine,
                "style_seed": style_seed.label_of(settings),
            }
        )
        if plan.mode == "cross_narration":
            plan = modes_w5.refresh_cross_candidates(plan, source_durations)
        return bind_contract(apply_transitions(plan))

    if mode == "raw_clip":
        return _finish(
            modes.build_raw_clip(
                scenes,
                highlights,
                strategy,
                material,
                history_spans=history_spans,
                storyline=storyline,
                promo_task=promo_task,
            )
        )
    if mode == "intro_narration":
        return _finish(
            modes.build_intro(
                scenes, strategy, material, settings=settings,
                source_durations=source_durations,
            )
        )
    if mode == "cross_narration":
        return _finish(
            modes_w5.build_cross(scenes, strategy, material, source_durations, settings)
        )
    if mode == "ultra_short_hook":
        return _finish(
            modes_w5.build_ultra_short(scenes, strategy, material, source_durations, settings)
        )
    if mode == "dialogue_narration":
        raise ValueError(
            "剧情解说为剧本驱动，不经规则编排（走 script_driver.script_dialogue_plan）"
        )
    if mode == "full_narration":
        return _finish(
            modes_w8.build_full(
                scenes, strategy, spine, source_durations, settings, material=material
            )
        )
    if mode == "dual_host_chat":
        return _finish(modes_p2.build_dual_host(scenes, strategy, material, settings))
    if mode == "inner_monologue":
        return _finish(modes_p2.build_monologue(scenes, strategy, material, settings))
    if mode == "long_story":
        return _finish(modes_p3.build_long_story(scenes, strategy, material, settings=settings))
    raise ValueError(f"模式暂未支持: {mode}（{MODE_LABELS.get(mode, mode)} 将随后续阶段启用）")


_NEAR_GAP_S = 1.0  # 近邻衔接阈值：段间隔小于此值视为同镜头连续推进
# 强拍呼吸窗（v0.2.6 W8·highlight 留白）：强拍句窗尾追加一段原声直通——旁白停、
# 剧情声透出来收尾（留白透原声，枪响回荡/人群嘈杂比静音有戏）。留白是标点
# 不是空格：只有 ScriptSegment.highlight 的句留，弱拍照常推进不设位。
_HIGHLIGHT_BREATH_S = 1.5
_HIGHLIGHT_BREATH_MIN_S = 0.8  # 剩余空间不足此值就不留（宁缺毋滥，留半截更怪）
# 镜头切点外扩吸附容差：0.7s 内有切点就扩过去（start 前扩/end 后扩，只加余地不吞内容）；
# 更宽会把解说与画面的对应关系拉远，更窄则大部分切点够不着。
_SHOT_TOL_S = 0.7
# 接缝判定：段开口与切点距离小于此值视为「落在换镜头上」（转 fade→cut 的依据）。
_SHOT_JOINT_EPS_S = 0.2


def _apply_tail_links(
    timeline: list[TimelineSegment],
    episode_map: dict[int, tuple[str, list[AsrSegment]]],
    durations: dict[int, float],
) -> None:
    """跨集窗接上尾集：本集画面只到集尾，多出来的那段从下一集开头取（S5）。

    为什么不把 end 压回集尾：压回去就是把话没说完的那半句剪掉——实测库里 80 段
    旁白有 8 段挂到集外，全是结尾 CTA（如集长 103.3s 配 103.267→105.267），压回去
    这 2s 的收尾话就没了。改成尾接之后，一段仍是一段：旁白一条、音频不断、画面从
    下一集开头续上，正是短剧成片里「话不停、画面换了」的正常观感。
    """
    numbers = sorted(durations)
    next_of = {n: numbers[i + 1] for i, n in enumerate(numbers[:-1])}
    number_of = {episode_id: number for number, (episode_id, _asr) in episode_map.items()}
    clamped = 0
    for segment in timeline:
        number = number_of.get(segment.episode_id)
        duration = durations.get(number or 0, 0.0)
        if not number or duration <= 0 or segment.end <= duration + 0.02:
            continue
        nxt = next_of.get(number)
        if nxt is None or nxt not in episode_map:
            # 最后一集（或下一集没素材）没有画面可接：压回集尾。这不是「剪掉话」的
            # 最优解，但没有尾集时它比留一段 ended 越界、成片尾巴空画更诚实——
            # 越界的音频会在混音里被画面长度截断，听起来是突然掐断，不是自然收尾。
            segment.end = round(duration, 2)
            clamped += 1
            continue
        segment.tail_episode_id = episode_map[nxt][0]
        segment.tail_start = 0.0
        segment.tail_end = round(min(segment.end - duration, durations.get(nxt, 0.0)), 3)
    if clamped:
        _emit(
            None,
            f"剧情解说有 {clamped} 段旁白挂到最后两集的集外，已压回集尾"
            "（没有下一集画面可接）",
            "warn",
        )


def build_from_script_episodes(
    episode_map: dict[int, tuple[str, list[AsrSegment]]],
    durations: dict[int, float],
    script: Script,
    strategy: StrategySpec,
    *,
    scene_cuts: dict[int, list[float]] | None = None,
) -> PlanData:
    """跨集剧本驱动编排：每个剧本片段按集号取对应集的素材画面。

    剪口精度两级吸附：先吸台词边界（对齐叙事），再外扩到镜头切点（对齐画面）——
    外扩只加画面余地不吞内容，剪口落在换镜头处，接缝读作一次正常转场而不是撕裂。
    切点缺失（旧库没跑场景检测）时第二级原值返回，退回纯台词吸附。
    """
    bounds_by_ep = {
        number: sorted({round(b, 2) for seg in asr for b in (seg.start, seg.end)})
        for number, (_episode_id, asr) in episode_map.items()
    }
    cuts_by_ep = {
        number: sorted({round(float(c), 2) for c in cuts})
        for number, cuts in (scene_cuts or {}).items()
    }

    def snap(number: int, value: float) -> float:
        candidates = bounds_by_ep.get(number, [])
        near = [b for b in candidates if abs(b - value) <= 1.5]
        return min(near, key=lambda b: abs(b - value)) if near else value

    def snap_to_shot(number: int, value: float, *, forward: bool) -> float:
        """外扩吸附镜头切点：start 向前（earlier）、end 向后（later）。"""
        cuts = cuts_by_ep.get(number, [])
        if forward:
            near = [c for c in cuts if value <= c <= value + _SHOT_TOL_S]
        else:
            near = [c for c in cuts if value - _SHOT_TOL_S <= c <= value]
        return min(near, key=lambda c: abs(c - value)) if near else value

    def on_shot_cut(number: int, value: float) -> bool:
        return any(abs(c - value) <= _SHOT_JOINT_EPS_S for c in cuts_by_ep.get(number, []))

    def limit_of(number: int, *, tail_slack_s: float = 0.0) -> float:
        """该集可用画面长度的硬上限；源长未知（0）时不拦截（留给回填后的守卫判）。

        `tail_slack_s`：正文窗的「源长 + 5s」老口径（剧本链允许一句话跨集）。
        """
        duration = durations.get(number, 0.0)
        return duration + tail_slack_s if duration > 0 else float("inf")

    def narration_span(
        number: int, text: str, start: float, *, narration_id: str
    ) -> TimelineSegment:
        # 钩子/CTA 这类追加槽的段尾夹到集尾：它们没有「本集讲到一半」的语义，
        # 越界就是给成片排一段没有画面的旁白（S3）。
        limit = limit_of(number)
        return TimelineSegment(
            episode_id=episode_map[number][0],
            start=round(start, 2),
            end=round(min(start + estimate_duration(text), limit), 2),
            audio="narration",
            subtitle_text=text,
            narration_id=narration_id,
        )

    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    cursors: dict[int, float] = {}
    shot_aligned: set[int] = set()

    first = script.segments[0]
    hook_start = snap_to_shot(first.episode, snap(first.episode, first.start), forward=False)
    hook_id = "n0"
    timeline.append(
        narration_span(first.episode, script.hook, hook_start, narration_id=hook_id)
    )
    texts.append(
        NarrationText(id=hook_id, text=script.hook, brief="开场钩子：抛出全片最大悬念")
    )
    cursors[first.episode] = hook_start + estimate_duration(script.hook)

    # 集尾为收尾 CTA 预留（S3 的「改锚」前置）：正文段撑到集尾，CTA 就只能挂在
    # 集外（真机库里 8/80 条越界旁白全是这种 cta-1）。预留按字数估算，不预留实测
    # 时长——规划期没有音频，估算偏小由回填期的收口兜。
    cta_reserve = estimate_duration(script.cta) if script.cta else 0.0
    last_ep = script.segments[-1].episode

    for order, segment in enumerate(script.segments, start=1):
        ep = segment.episode
        # 正文窗保留「源长 + 5s」的老口径：剧本链允许一句话跨集（0.2.7 真机裁决：
        # 素材讲到集尾而话没说完，压回集尾会把后面几句压成零长度、成片凭空少一段）。
        # 跨集窗由渲染层按尾段接续（S5），这里只用预留把 CTA 的位置空出来。
        limit = limit_of(ep, tail_slack_s=5.0)
        if cta_reserve and ep == last_ep:
            limit = max(limit - cta_reserve, cursors.get(ep, 0.0) + 0.5)
        cursor = cursors.get(ep, 0.0)
        start_candidate = snap_to_shot(ep, snap(ep, segment.start), forward=False)
        # 近邻衔接：与上一段结尾间隔 <1s 时贴合，消除微跳跃观感（≥1s 的
        # 场景跳转是叙事需要，保留）
        if 0.0 < start_candidate - cursor < _NEAR_GAP_S:
            start_candidate = cursor
        start = max(start_candidate, cursor)
        end = min(
            max(snap_to_shot(ep, snap(ep, segment.end), forward=True), start + 0.5),
            limit,
        )
        if end <= start:
            continue
        body_id = f"n{order}"
        timeline.append(
            TimelineSegment(
                episode_id=episode_map[ep][0],
                start=round(start, 2),
                end=round(end, 2),
                audio="narration",
                subtitle_text=segment.text,
                narration_id=body_id,
            )
        )
        # 本段开口正落在镜头切点上：接缝是画面自身的换镜头，硬切比叠淡更干净
        # （fade 盖在真实 shot change 上反而发糊）；不足 1s 的贴缝本来就是 cut。
        if (
            len(timeline) > 1
            and timeline[-1].episode_id == timeline[-2].episode_id
            and on_shot_cut(ep, start)
        ):
            shot_aligned.add(len(timeline) - 1)
        # 情绪两路来源（emotion.for_item：显式 emo 优先，其次 role/brief）：
        # ①模型写稿时可选标的语气档（不确定就留空）；②结构兜底——强拍段给「强拍」
        # 角色。整篇线此前只给 text，配音时 12 段里 11 段推不出情绪、全部平读
        # （2026-12-09 真机实测）。
        texts.append(
            NarrationText(
                id=body_id,
                text=segment.text,
                emo=segment.emo,
                role="强拍" if segment.highlight else "",
            )
        )
        if segment.highlight:
            breath_end = min(end + _HIGHLIGHT_BREATH_S, durations.get(ep, 0.0))
            if breath_end - end >= _HIGHLIGHT_BREATH_MIN_S:
                timeline.append(
                    TimelineSegment(
                        episode_id=episode_map[ep][0],
                        start=round(end, 2),
                        end=round(breath_end, 2),
                        audio="original",
                    )
                )
                cursors[ep] = breath_end
                continue
        cursors[ep] = end

    if script.cta != "":
        cta_id = f"n{len(script.segments) + 1}"
        timeline.append(
            narration_span(
                last_ep, script.cta, cursors.get(last_ep, 0.0), narration_id=cta_id
            )
        )
        texts.append(NarrationText(id=cta_id, text=script.cta, role="收尾引导"))

    # 最后一道集尾避让：只收「追加槽挂到集外」这类没有画面可压的窗；正文窗跨集
    # 按老口径放行（allow_crossing=True），由渲染层拆两段接。
    known_durations = {
        episode_map[number][0]: duration
        for number, duration in durations.items()
        if duration > 0
    }
    timeline, tail_report = fit_tail_windows(
        timeline, known_durations, allow_crossing=True
    )
    if tail_report.get("dropped"):
        _emit(
            None,
            f"剧情解说集尾避让丢了 {tail_report['dropped']} 段旁白"
            "（最后几秒连 1s 都让不出来）",
            "warn",
        )
    _apply_tail_links(timeline, episode_map, durations)

    return apply_transitions(
        PlanData(
            mode="dialogue_narration",
            timeline=timeline,
            narration_texts=texts,
            strategy=strategy,
            planner="llm_script",
        ),
        prefer_cuts=frozenset(shot_aligned),
    )


def parse_asr_segments(asr_json: str) -> list[AsrSegment]:
    return [AsrSegment.model_validate(item) for item in json.loads(asr_json)]
def _rewrite_and_resynth(
    unplaced: list[dict[str, Any]],
    voiced: dict[str, tuple[str, str, float]],
    plan: PlanData,
    pool: _EnginePool,
    settings: dict[str, str],
    speed: str,
    work_dir: Path,
    cache_dir: Path,
    rewrite_for_fit: Callable[[str, int], str | None],
    log: LogFn | None,
) -> dict[str, int]:
    """对放不下的段做一轮定向收短＋重新合成；返回本轮统计（accepted=0 即无进展）。

    目标字数按本段实测语速推（字/秒 × 空隙秒），不另设语速常量。收短结果
    必须过长度验收（≤目标字数，#16）：删两三个字的「伪收短」重合成后大概率
    仍放不下，白付一轮 TTS+回排。重写或重合成单段失败都只留痕跳过（该段走
    弃段路径），绝不牵连整条方案。
    """
    stats = {"rewritten": 0, "accepted": 0, "rejected_same": 0, "rejected_long": 0,
             "resynth_fail": 0}
    items = {item.id: item for item in plan.narration_texts}
    for entry in unplaced:
        slot = str(entry["slot"])
        text = str(entry["text"])
        duration = float(entry["duration"])
        gap_s = float(entry["gap_s"])
        cps = len(text) / duration if duration > 0 else 4.0
        # 呼吸扣减（W2 停顿协议）：收短目标先扣 0.3s 段间呼吸——收短出来的段
        # 也不再贴满窗口；小空隙不扣（保内容优先）。
        breath = PAUSE_BREATH_S if gap_s >= PAUSE_BREATH_MIN_GAP_S else 0.0
        target_chars = max(8, int((gap_s - breath) * cps))
        try:
            new_text = rewrite_for_fit(text, target_chars)
        except Exception as exc:  # noqa: BLE001 - LLM 失败不致命：该段回退弃段路径
            _emit(log, f"旁白 {slot} 收短重写失败（{type(exc).__name__}: {exc}）", "warn")
            continue
        if not new_text or new_text.strip() == text.strip():
            stats["rejected_same"] += 1
            continue
        stats["rewritten"] += 1
        if len(new_text.strip()) > target_chars:
            stats["rejected_long"] += 1
            _emit(
                log,
                f"旁白 {slot} 收短稿 {len(new_text.strip())} 字仍超目标 "
                f"≤{target_chars}，弃用重写结果（免白付一轮 TTS）",
                "warn",
            )
            continue
        # 收短产出过全链同款两道零容忍出口：数字中文化（「2,000斤」配音全毁）与
        # 元叙述硬闸（「画面里」进 TTS=零容忍破防）。命中元叙述弃用重写结果，
        # 该段回退弃段路径——收短是增强，不能成为病灶入口。
        new_text = repair_narration(new_text.strip())
        from dramaclip.engines.narration.audit import (  # noqa: PLC0415 - 防 import 环
            _METANARRATIVE_RE,
        )

        if _METANARRATIVE_RE.search(new_text):
            _emit(log, f"旁白 {slot} 收短稿含元叙述字眼，弃用重写结果", "warn")
            continue
        item = items.get(slot)
        voice = (
            pool.voice_for_item(item, settings)
            if item is not None
            else pool.voice_for(settings)
        )
        try:
            audio_path = pool.synthesize_item(
                slot,
                new_text,
                voice,
                speed,
                work_dir,
                cache_dir,
                emo=emotion.for_item(item),
            )
            new_dur = tts_base.audio_duration_s(audio_path)
        except Exception as exc:  # noqa: BLE001 - 重合成失败不致命：该段回退弃段路径
            stats["resynth_fail"] += 1
            _emit(log, f"旁白 {slot} 收短后重新合成失败（{exc}），保留原音频", "warn")
            continue
        if not new_dur or new_dur <= 0:
            stats["resynth_fail"] += 1
            continue
        audio_path, new_dur = _align_to_hook_slot(slot, audio_path, float(new_dur), log)
        voiced[slot] = (str(audio_path), new_text, float(new_dur))
        stats["accepted"] += 1
        _emit(
            log,
            f"旁白 {slot} 实测 {duration:.2f}s 超出 {gap_s:.2f}s 空隙，已收短至 "
            f"{len(new_text)} 字（目标 ≤{target_chars}）重新合成，实测 {float(new_dur):.2f}s",
        )
    return stats


_ULTRA_SLOT_LABELS = {"hook-1": "钩子", "cta-1": "结尾引导"}


def _ultra_fit_error(
    required_left: list[dict[str, Any]],
    fit_stats: dict[str, int],
    rewriter_available: bool,
) -> RuntimeError:
    """超短核心槽收短耗尽后的可行动终态错误（候选明细已进日志，不堆进异常）。"""
    parts: list[str] = []
    for entry in required_left:
        label = _ULTRA_SLOT_LABELS.get(str(entry["slot"]), str(entry["slot"]))
        parts.append(
            f"{label}实测 {float(entry['duration']):.1f}s，"
            f"候选可用画面最多约 {float(entry['gap_s']):.1f}s"
        )
    rounds = int(fit_stats.get("rounds") or 0)
    accepted = int(fit_stats.get("accepted") or 0)
    if not rewriter_available:
        action = "当前未配置可用的文案模型，未能自动收短重配；可在模型中心配置文案模型后重试。"
    elif rounds > 0:
        action = f"已自动收短重配 {rounds} 轮（成功重配 {accepted} 段）仍未压进可用画面。"
    else:
        action = "自动收短未产生更短的成稿。"
    return RuntimeError(
        "超短方案的核心旁白在候选素材内放不下："
        + "；".join(parts)
        + "。"
        + action
        + "可缩短对应文案后重新生成，或改用交叉解说、剧情解说等长内容模式，"
        "也可选用素材更长的集；旁白音频不会被裁剪。"
    )


def _build_tts_pools(
    base_pool: _EnginePool,
    slots: int,
    *,
    engine_setting: str,
    models_dir: Path | None,
    log: LogFn | None,
    settings: dict[str, str],
    data_dir: Path | None,
    profile: dict[str, Any] | None = None,
) -> list[_EnginePool]:
    """按槽位预建引擎池：槽位 0 复用调用方那台，其余各造一台并绑自己的 worker 槽位。

    开跑前一次建齐（而不是合成中途按需补）是为了让「引擎实例 ↔ 线程」的绑定在
    并行开始前就固定下来——中途补池迟早会有人在半路共享到同一台引擎。
    """
    pools = [base_pool]
    for slot in range(1, slots):
        pools.append(
            _EnginePool(
                engine_setting,
                models_dir,
                log,
                api_key=settings.get("tts.api_key", ""),
                model=model_for_tts_settings(settings),
                base_url=settings.get("tts.base_url", ""),
                device=str(settings.get("tts.device") or "auto"),
                data_dir=data_dir,
                worker_slot=slot,
                profile=profile,
            )
        )
    return pools


def _synth_one_item(
    item: NarrationText,
    slot_pool: _EnginePool,
    *,
    settings: dict[str, str],
    speed: str,
    work_dir: Path,
    cache_dir: Path,
    log: LogFn | None,
) -> tuple[str, tuple[str, str, float]]:
    """合成一段并回填 (audio_path, text, duration)：并行槽位的执行单元。

    段级 voice 优先（双人对谈的双音色）——但仅当它对当前引擎有意义：
    双人/独白槽位硬编码的是 Edge 音色名，引擎切到克隆系后名字不再是文件，
    必须回退引擎默认音色（voice_for），否则克隆引擎拿名字当路径报错。
    """
    voice = slot_pool.voice_for_item(item, settings)
    try:
        audio_path = slot_pool.synthesize_item(
            item.id,
            item.text,
            voice,
            speed,
            work_dir,
            cache_dir,
            emo=emotion.for_item(item),
        )
        duration = tts_base.audio_duration_s(audio_path)
    except Exception as exc:  # noqa: BLE001 - 任何配音失败都是方案失败，原因要原样带出
        raise RuntimeError(
            f"旁白 {item.id} 合成失败（engine={slot_pool.label}）："
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if not duration or duration <= 0:
        raise RuntimeError(f"旁白 {item.id} 合成后音频时长无效（{duration}s）")
    # hook 槽位对齐策略机（批次二）：只对硬槽位段（intro-1）可能变速，
    # 其余段原样通过。失败保留原音频，不影响下面的回填与越界守卫。
    audio_path, duration = _align_to_hook_slot(item.id, audio_path, float(duration), log)
    return item.id, (str(audio_path), item.text, float(duration))


def _voice_all_items(
    plan: PlanData,
    pool: _EnginePool,
    *,
    engine_setting: str,
    models_dir: Path | None,
    log: LogFn | None,
    settings: dict[str, str],
    data_dir: Path | None,
    work_dir: Path,
    cache_dir: Path,
    speed: str,
    on_progress: Callable[[int, int], None] | None = None,
    on_eta: Callable[[float | None], None] | None = None,
    cancel: threading.Event | None = None,
    profile: dict[str, Any] | None = None,
) -> tuple[dict[str, tuple[str, str, float]], dict[str, Any]]:
    """把整条方案的旁白逐段合成完（按算力预算决定串行还是并行）。

    返回 (逐段结果, 各槽位汇总后的算力回执)。并行度由全局算力预算裁决
    （`hardware.tts_parallel`，0=自动）：本地克隆引擎一个槽位一个 worker 进程，
    槽位一多就抢线程，所以「开几个」只能有一个决策点。缺键一律当 1（串行）：
    生产 settings 经 config.load 必带该键，而测试/脚本手搭的 settings 不带——
    缺键就多开 worker 等于让「显式引擎只构造一次」这类断言凭空变红，把风险留给
    看不见的现场。

    算力回执必须汇总所有槽位：只报槽位 0 会把并行 worker 的真实落点藏掉，设备
    账变成假账。并行池用完即还内存（槽位 0 的池留给上层定向重写继续用）。

    `on_eta`（剩余秒数，样本不足时 None）在每段完成后回调一次，口径见
    `narration.eta`：只用本作业实测的每字秒数，不查机型表。
    """
    slots = compute_budget.tts_workers(
        settings.get("hardware.tts_parallel", "1"), engine_setting
    )
    _emit(log, compute_budget.budget_label(engine_setting, slots))
    pools = _build_tts_pools(
        pool,
        slots,
        engine_setting=engine_setting,
        models_dir=models_dir,
        log=log,
        settings=settings,
        data_dir=data_dir,
        profile=profile,
    )
    # 槽位总数要在首次合成**之前**告知引擎：worker 的线程预算按它平分，spawn 之后
    # 再改就晚了（torch 线程数只在进程启动阶段可设）。
    for one_pool in pools:
        one_pool.set_worker_layout(slots)
    tracker = EtaTracker()
    tracker.start(sum(len(item.text) for item in plan.narration_texts))
    runner = SlotRunner(
        slots=slots,
        pool_factory=lambda slot: pools[slot],
        work=with_eta(
            partial(
                _synth_one_item,
                settings=settings,
                speed=speed,
                work_dir=work_dir,
                cache_dir=cache_dir,
                log=log,
            ),
            tracker=tracker,
            on_eta=on_eta,
            chars_of=lambda item: len(item.text),
        ),
        on_progress=on_progress,
        cancel=cancel,
        cancel_message="导出已取消：配音在段间中断",
    )
    try:
        voiced = runner.run(plan.narration_texts)
    finally:
        for extra_pool in pools[1:]:
            extra_pool.release_engines()
    reports: dict[str, Any] = {}
    for one_pool in pools:
        for report in one_pool.compute_reports():
            reports.setdefault(report.component, report)
    return voiced, reports


def synthesize_narration_texts(
    plan: PlanData,
    settings: dict[str, str],
    work_dir: Path,
    models_dir: Path | None = None,
    *,
    source_durations: dict[str, float],
    log: LogFn | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    on_eta: Callable[[float | None], None] | None = None,
    data_dir: Path | None = None,
    rewrite_for_fit: Callable[[str, int], str | None] | None = None,
    scene_cuts: dict[str, list[float]] | None = None,
    dialogue_spans: dict[str, list[tuple[float, float]]] | None = None,
    cancel: threading.Event | None = None,
    profile: dict[str, Any] | None = None,
) -> PlanData:
    """逐段合成旁白并按 narration_id 回填时长与解说字幕。

    `profile`：项目绑定的音色卡（`voice_profiles` 行）。传了它就插在「角色档之后、
    引擎默认之前」参与取音色，并且 `id8@fp8` 进缓存键——换卡必须重合成，没绑卡
    （None/空）时缓存键逐字节不变，历史配音照旧命中。

    `cancel`（稳定收尾批）：段循环头逐段检查——IndexTTS CPU 档单段 2~3 分钟，
    此前取消只在导出入口查一次、配音循环内无效，取消一个几十段的配音导出
    会白跑小时级（白占 worker 与云端费用）。取消异常上抛由外层按
    cancel_event 判 cancelled 落账。

    `source_durations` 是 {集 id: 源片秒数}，必填而非可选：回填会把段尾改成
    `start + 实测音频时长`，只有拿到源长才知道这个窗口还在不在素材里。给默认值
    就等于给「跳过检查」开门，而跳过检查的代价是成片把旁白说到一半掐掉（见
    `_assert_within_source`）。

    `log` 是可选的 (level, message) 回调（api 侧接 notifier.log），每段合成都会
    留下 engine_requested/engine_used/fallback_used/fallback_reason 溯源记录；
    不传则只写模块级 logger。引擎纪律见 `_EnginePool`：显式不回退，auto 才回退。

    `on_eta`（剩余秒数 | None）：进度文案的估算出口，每段完成回调一次；样本不足
    时给 None（不拿首段含冷启的墙钟冒充）。口径与剔除规则见 `narration.eta`。

    `data_dir` 是设备解析入口（给工厂读运行环境安装态），没有它引擎按自身的 auto
    语义走。不从 `models_dir.parent` 反推：`models_dir` 是调用方给的，测试里常是
    tmp_path，猜出来的目录读 marker 会把「测试目录没装运行环境」读成「本机没装」。

    `rewrite_for_fit(text, target_chars) -> 新文案 | None`：实测时长装不进画面空隙时
    的定向收短出口（api 层接 LLM）。不传或重写无效时，放不下的段两轮后直接弃段
    留痕——业主裁决 2026-10-26：素材时长不够或太长应重新选取判断，而不是整条
    方案判失败。`_assert_within_source` 收窄为最终防线：重排与弃段消化后仍越界
    只可能是代码不变量被破坏。
    """
    _assert_voiceable(plan)
    if not plan.narration_texts:
        return plan
    engine_setting = settings.get("tts.engine", "")
    pool = _EnginePool(
        engine_setting,
        models_dir,
        log,
        api_key=settings.get("tts.api_key", ""),
        model=model_for_tts_settings(settings),
        base_url=settings.get("tts.base_url", ""),
        device=str(settings.get("tts.device") or "auto"),
        data_dir=data_dir,
        profile=profile,
    )
    # 音色按引擎独立成键；兼容升级前仅存全局 tts.voice 的旧库。
    # auto 链下每段可能落在不同引擎上，段级 voice 缺省时逐引擎取键。
    speed = str(settings.get("tts.speed", "") or "")
    if pool.voice_pairs_unconfigured(plan.narration_texts, settings):
        # 一个人配两个角色听着就是自己跟自己对话：不拦片，但必须让人看得见
        _emit(
            log,
            "双人对谈的两个角色还没分别配参考音（tts.voice.audiocpp.a / .b），"
            "这一稿两人同色；在引擎页各传一段参考音频就能分开",
            "warn",
        )
    cache_dir = work_dir / "cache"
    voiced, compute_reports = _voice_all_items(
        plan,
        pool,
        engine_setting=engine_setting,
        models_dir=models_dir,
        log=log,
        settings=settings,
        data_dir=data_dir,
        work_dir=work_dir,
        cache_dir=cache_dir,
        speed=speed,
        on_progress=on_progress,
        on_eta=on_eta,
        cancel=cancel,
        profile=profile,
    )
    _evict_cache(cache_dir, _CACHE_MAX_BYTES)

    # 布局分发（2026-10-06 业主裁决「先出语音、再选画面」）：超短（带候选池）与
    # 交叉的时间轴在编排期只是占位（超短三拍互相重叠、交叉桥段叠在下个场景开头），
    # 实测时长到手后按模式规则**整体重铺**；其余模式（intro/full/ducker/对谈/
    # 独白/剧本驱动）时间轴承载语义（闪前预告、ASR 吸附、台词对位），走下方的
    # 游标修补——修补的头部扩展/尾部收口对所有模式仍是兜底。
    #
    # 装不下的段不再判死（业主裁决 2026-10-26「素材时长不够，或者太长，应该重新
    # 选取判断，而不是失败」）：重排 → 定向收短重写 → 重合成 → 重回排，至多两轮；
    # 仍放不下的段弃用留痕，成片继续。超短模式自带候选池全量重选与如实报错语义，
    # 不进重写循环。
    timeline: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    # 跨轮最大空隙账（#16）：桥段改锚后空隙变化，本轮首选空隙小于历史最大时
    # 收短目标会被压得过狠——按每槽历史最大空隙定目标，改锚腾出的空间用得上。
    gap_best: dict[str, float] = {}
    fit_stats = {"rewritten": 0, "accepted": 0, "rejected_same": 0, "rejected_long": 0,
                 "resynth_fail": 0, "rounds": 0}
    for attempt in range(3):
        timeline, unplaced = layout_after_tts(
            plan, voiced, source_durations, log, scene_cuts, dialogue_spans
        )
        if not unplaced or rewrite_for_fit is None or attempt >= 2:
            break
        for entry in unplaced:
            gap_best[str(entry["slot"])] = max(
                gap_best.get(str(entry["slot"]), 0.0), float(entry["gap_s"])
            )
        enriched = [
            {
                **entry,
                "gap_s": max(float(entry["gap_s"]), gap_best.get(str(entry["slot"]), 0.0)),
            }
            for entry in unplaced
        ]
        fit_stats["rounds"] += 1
        stats = _rewrite_and_resynth(
            enriched,
            voiced,
            plan,
            pool,
            settings,
            speed,
            work_dir,
            cache_dir,
            rewrite_for_fit,
            log,
        )
        for key in ("rewritten", "accepted", "rejected_same", "rejected_long", "resynth_fail"):
            fit_stats[key] += stats[key]
        if stats["accepted"] == 0:
            break
    # 超短钩子/CTA 是结构核心，不能像交叉桥段那样弃段后出残片：收短循环耗尽仍
    # 放不下时，给可行动终态错误（配置模型/缩短文案/换模式/换长集），不进导出。
    required_left = [entry for entry in unplaced if entry.get("required")]
    if required_left:
        raise _ultra_fit_error(required_left, fit_stats, rewrite_for_fit is not None)

    for entry in unplaced:
        _emit(
            log,
            f"旁白 {entry['slot']} 实测 {entry['duration']:.2f}s，最大可用空隙只有 "
            f"{entry['gap_s']:.2f}s，收短重写后仍放不下——该段弃用，成片继续"
            f"（不裁音、不重播）：{entry['text'][:24]}…",
            "warn",
        )
    if unplaced:
        _emit(log, f"共 {len(unplaced)} 段旁白放不进画面空隙被弃用", "warn")
    # fit 遥测（#17）：空转与否不再靠翻日志——一轮汇总进任务详情，喂持续优化。
    if fit_stats["rounds"] > 0:
        _emit(
            log,
            "fit 重排循环：{rounds} 轮，重写 {rewritten} 段（采纳 {accepted}，"
            "原文打回 {rejected_same}，超目标打回 {rejected_long}，合成失败 "
            "{resynth_fail}），最终弃段 {dropped}".format(dropped=len(unplaced), **fit_stats),
        )
    _assert_within_source(timeline, source_durations)
    updated = [
        item.model_copy(
            update={
                "audio_path": voiced[item.id][0],
                "duration": voiced[item.id][2],
                # 定向重写后文案已换血（voiced 里存的是实际配音文本），方案里的
                # narration_texts 必须同步，否则详情页展示的还是收短前的旧稿。
                "text": voiced[item.id][1],
            }
        )
        for item in plan.narration_texts
    ]
    # 段级重写也会真推理（重写循环在下面用 pool），所以算力回执已在
    # `_voice_all_items` 里按槽位汇总好，这里直接用。
    # timeline 是裸 dict，必须过 model_validate 才是模型实例，导出层按属性读段
    laid = PlanData.model_validate(
        {
            **plan.model_dump(),
            "narration_texts": updated,
            "timeline": timeline,
            "compute": [report.to_dict() for report in compute_reports.values()],
        }
    )
    # 转场判定按最终窗口重算：此前只有超短/交叉重铺后重算，走游标修补的模式
    # 段界被挪后 fade/cut 判定失真（该 cut 处叠 fade，2026-10-27 审计）。
    laid = apply_transitions(laid)
    # 结构最终防线：重铺产物不回写 plan_data，export 门的 defects 查的还是
    # 占位时间轴——负起点/非正窗若不在这一步拦下就直接进 ffmpeg（静默截断或
    # 坏片）。与「素材不 fit 重新选取而非失败」不冲突：那是间隙预算问题（上面
    # 已由重写循环+弃段留痕消化），这里是布局代码必须保证的硬不变量。
    structural = structural_defects(laid)
    if structural:
        raise RuntimeError(
            "配音后重铺产出结构缺陷（布局 bug，请反馈日志）："
            + "；".join(structural)
        )
    return laid

