"""模式结构审查：每个模式承诺的结构，在时间轴上是否真的发生。

与另外两套审查互补，各查一层：

- ``audit`` / ``copy_audit``：文案写得对不对（措辞、事实、CTA 合规）
- ``exporter.selfcheck``：成片技术合规吗（时长、静音、冻帧、音画同步）
- **本模块**：这个模式承诺的形态做到了没有
  （对谈是不是交替、片头是不是真的前置、原声是不是每段都有台词）

2026-12-07 立标准：九模式从早期定稿后没被回头检查过，根因是从来没有
「这个模式做得算不算合格」的定义。没有靶子，优化只能靠感觉。

口径与 ``audit`` 一致：只报「哪条结构没守住 + 怎么改」，不给综合分。
``hard`` = 结构不成立（该方案不该出）；``soft`` = 形态走样（可出，但需人看一眼）。

已知边界：
- 只判能从 ``PlanData`` + 可选 ``material`` 推出来的结构，不判「像不像真人聊」这类
  需要听觉判断的事（那归盲测）。
- 说话人相关判据要等 ``material.asr[].speaker`` 可靠才有意义，现在只在能判时判，
  判不出来就跳过——不报「无法判定」这种噪音。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from dramaclip.engines.narration import mode_vocab
from dramaclip.engines.narration.casting import MaterialByEpisode
from dramaclip.engines.narration.findings import Finding, ReviewReport
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

_LAYER = "structure"
_INTRO_SLOT = "intro-1"
_CTA_SLOT = "cta-1"
# 连续几段同类音频算「没有交替」：两段是正常呼吸（如钩子 + 正片开场），
# 三段同类才是结构走样。
_ALTERNATION_RUN = 3
#: 相邻取景窗因帧取整/压底床重叠产生的小幅起点回退不算跳序。
_ORDER_TOLERANCE_S = 0.25
#: 片头模式允许先放一个高潮窗，再回到该集故事起点；每集只豁免这一次冷启动回跳。
_COLD_OPEN_RESET_MODES = frozenset({"intro_narration"})


def _fail(
    rule_id: str,
    severity: str,
    message: str,
    *,
    location: str = "",
    fix_hint: str = "",
) -> Finding:
    return Finding(
        rule_id=rule_id,
        layer=_LAYER,
        severity=severity,
        passed=False,
        message=message,
        location=location,
        needs_human=severity == "soft",
        fix_hint=fix_hint,
    )


def _audio_run(timeline: Sequence[object]) -> tuple[str, int] | None:
    """最长连续同类音频：返回 (audio, 段数)，全空返回 None。"""
    longest: tuple[str, int] | None = None
    run_audio: str | None = None
    run_len = 0
    for segment in timeline:
        audio = str(getattr(segment, "audio", "original"))
        if audio == run_audio:
            run_len += 1
        else:
            run_audio, run_len = audio, 1
        if longest is None or run_len > longest[1]:
            longest = (audio, run_len)
    return longest


# ---------------------------------------------------------------------------
# 通用：任何模式都该成立的两条
# ---------------------------------------------------------------------------


def _common(plan: PlanData) -> list[Finding]:
    found: list[Finding] = []
    for index, segment in enumerate(plan.timeline):
        if segment.end - segment.start <= 0:
            found.append(
                _fail(
                    "MODE_NONPOSITIVE_DURATION",
                    _FS("MODE_NONPOSITIVE_DURATION"),
                    f"第 {index + 1} 段时长不为正（{segment.start}–{segment.end}）",
                    location=f"timeline[{index}]",
                    fix_hint="这一段渲染出来是 0 秒或倒放，重掷或检查取景边界",
                )
            )
            break
    # 记录同集上一取景窗起点。不能拿上一段 end 比较：旁白/压底段会保留原声床，
    # 后一个原声窗与它重叠是正常混音结构，并不代表时间轴倒放。
    last_start: dict[str, float] = {}
    cold_reset_used: set[str] = set()
    # 纯原片剪辑的两种形态按设计重排时间轴：投流切片 climax 前置开场、二创回顾按
    # 冲突分降序跳时间序——同集内「回到更早位置」是形态承诺，不是走样（结尾钩子片
    # 仍是时间序，照查）。
    try:
        exempt = mode_vocab.policy_of(plan.mode).order_exempt_promo
    except KeyError:
        exempt = ()
    reorder_by_design = plan.promo_task in exempt
    for index, segment in enumerate(plan.timeline if not reorder_by_design else []):
        previous_start = last_start.get(segment.episode_id)
        inverted = (
            previous_start is not None
            and segment.start + _ORDER_TOLERANCE_S < previous_start
        )
        cold_open_reset = (
            inverted
            and plan.mode in _COLD_OPEN_RESET_MODES
            and segment.episode_id not in cold_reset_used
        )
        if cold_open_reset:
            # 片头钩子先取后段高潮，再回到故事起点；每集只放行这一次设计内回跳。
            cold_reset_used.add(segment.episode_id)
        elif inverted:
            found.append(
                _fail(
                    "MODE_ORDER_INVERTED",
                    _FS("MODE_ORDER_INVERTED"),
                    f"第 {index + 1} 段在同集内回到更早的位置，时间轴会跳回",
                    location=f"timeline[{index}]",
                    fix_hint="多为选段后未按时间序重排；换角度重掷通常恢复",
                )
            )
            break
        last_start[segment.episode_id] = segment.start
    return found


# ---------------------------------------------------------------------------
# 按模式
# ---------------------------------------------------------------------------


def _audit_raw_clip(
    plan: PlanData, material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    found: list[Finding] = []
    if any(segment.audio != "original" for segment in plan.timeline):
        found.append(
            _fail(
                "MODE_RAW_NOT_ORIGINAL",
                _FS("MODE_RAW_NOT_ORIGINAL"),
                "原声直出出现了非原声段（旁白/压底），这个模式没有旁白槽位",
                fix_hint="编排器应只产出 original 段；出现即取景/回填链路串了模式",
            )
        )
    if material is not None:
        silent: list[int] = []
        for index, segment in enumerate(plan.timeline):
            entry = material.get(segment.episode_id)
            if entry is None:
                continue  # 缺该集原料不误杀（与原声直出的哑段过滤同口径）
            if not any(
                seg.end > segment.start and seg.start < segment.end for seg in entry.asr
            ):
                silent.append(index)
        if silent:
            where = ", ".join(str(i + 1) for i in silent[:5])
            found.append(
                _fail(
                    "MODE_RAW_DIALOGUE_GAP",
                    _FS("MODE_RAW_DIALOGUE_GAP"),
                    f"{len(silent)} 段没有台词在场（第 {where} 段）",
                    fix_hint="原声直出的卖点是原声台词，哑段混进来比少一段更伤；重掷可换开",
                )
            )
    return found


def _audit_intro(
    plan: PlanData, _material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    found: list[Finding] = []
    if not plan.timeline or plan.timeline[0].narration_id != _INTRO_SLOT:
        found.append(
            _fail(
                "MODE_INTRO_SLOT_MISSING",
                _FS("MODE_INTRO_SLOT_MISSING"),
                "首段不是片头钩子槽位（intro-1），预告式的前置就没了",
                location="timeline[0]",
                fix_hint="首段必须挂 intro-1；被顶走说明排序或长度回填改写了首段",
            )
        )
    if not any(segment.narration_id == _CTA_SLOT for segment in plan.timeline):
        # CTA 可选：不写导看、收尾停在悬念上也成立；只有写了
        # 导看才需要 cta-1 承接。缺槽只作软提醒，不拦交付。
        found.append(
            _fail(
                "MODE_INTRO_NO_CTA",
                _FS("MODE_INTRO_NO_CTA"),
                "结尾没有 CTA 槽位（CTA 可选：不写导看也成立，写了才需 cta-1 承接）",
                fix_hint="如需导看可在编排器补 cta-1 段；不写导看不影响交付",
            )
        )
    return found


def _audit_cross(
    plan: PlanData, _material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    found: list[Finding] = []
    run = _audio_run(plan.timeline)
    if run is not None and run[1] >= _ALTERNATION_RUN:
        found.append(
            _fail(
                "MODE_CROSS_NOT_ALTERNATING",
                _FS("MODE_CROSS_NOT_ALTERNATING"),
                f"连续 {run[1]} 段都是「{run[0]}」，交叉解说变成了整段同质",
                fix_hint="多为原声窗被吞或桥段占位未铺；重掷可换开",
            )
        )
    return found


def _audit_full(
    plan: PlanData, _material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    found: list[Finding] = []
    if any(segment.audio == "original" for segment in plan.timeline):
        found.append(
            _fail(
                "MODE_FULL_ORIGINAL_ISLAND",
                _FS("MODE_FULL_ORIGINAL_ISLAND"),
                "全剧串讲出现了未被压底的原声段，节奏会突然中断",
                fix_hint="全片解说应全程 ducked；孤立原声段多为槽位未配对",
            )
        )
    return found


def _audit_dialogue(
    plan: PlanData, _material: MaterialByEpisode | None, episodes: Sequence[str] | None
) -> list[Finding]:
    if not episodes:
        return []
    allowed = set(episodes)
    outside = [segment.episode_id for segment in plan.timeline if segment.episode_id not in allowed]
    if outside:
        return [
            _fail(
                "MODE_DIALOGUE_EPISODE_SHIFT",
                _FS("MODE_DIALOGUE_EPISODE_SHIFT"),
                f"时间轴用了方案声明之外的 {len(set(outside))} 集素材，成片和文案的取材对不上",
                fix_hint="剧本驱动的时间轴必须落在选中角度声明的集内；越界说明取材映射串了",
            )
        ]
    return []


def _audit_dual_host(
    plan: PlanData, _material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    found: list[Finding] = []
    # 2026-12-07 骨架重做后时间轴是「原声证据段 + 旁白段」交替：只有旁白段该被
    # 压低，证据段必须全音量——按旧口径「全段 ducked」判，新骨架会被整条误报。
    narrated = [segment for segment in plan.timeline if segment.narration_id]
    if any(segment.audio != "ducked" for segment in narrated):
        found.append(
            _fail(
                "MODE_DUAL_NOT_DUCKED",
                _FS("MODE_DUAL_NOT_DUCKED"),
                "对谈段不是压底混音，原声会被整段丢掉",
                fix_hint="对谈要让人听到剧；旁白段 audio 应为 ducked",
            )
        )
    if plan.timeline and not any(segment.audio == "original" for segment in plan.timeline):
        found.append(
            _fail(
                "MODE_DUAL_NO_EVIDENCE",
                _FS("MODE_DUAL_NO_EVIDENCE"),
                "全片没有一句原声：两个人在干聊，观众看不到剧里到底怎么了",
                fix_hint="每个冲突峰前应有一句原声证据段（锚最强台词 span）",
            )
        )
    voices = [text.voice for text in plan.narration_texts]
    if len(set(voices)) < 2:
        found.append(
            _fail(
                "MODE_DUAL_SINGLE_VOICE",
                _FS("MODE_DUAL_SINGLE_VOICE"),
                "对谈只配到一个音色，两个人在聊不成立",
                fix_hint="A/B 两个音色都必须落到槽位",
            )
        )
    run = 0
    longest = 0
    for index, voice in enumerate(voices):
        # 只查「同一音色连续出现」，不假定哪一个是 A：音色名归设置，不归审查。
        if index > 0 and voice == voices[index - 1]:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
    if longest >= _ALTERNATION_RUN:
        found.append(
            _fail(
                "MODE_DUAL_NOT_ALTERNATING",
                _FS("MODE_DUAL_NOT_ALTERNATING"),
                f"同一个音色连说 {longest} 段，对谈变成了独白",
                fix_hint="槽位应 A/B 交替；连续同类多为段落数或排序被改",
            )
        )
    return found


def _audit_monologue(
    plan: PlanData, _material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    voices = {text.voice for text in plan.narration_texts if text.voice}
    if len(voices) > 1:
        return [
            _fail(
                "MODE_MONO_MULTI_VOICE",
                _FS("MODE_MONO_MULTI_VOICE"),
                f"内心独白出现了 {len(voices)} 个音色，一个人的 OS 不成立",
                fix_hint="全片只应有一个音色",
            )
        ]
    return []


_LONG_HOOK_TAILS = ("？", "?", "！", "!", "…", "...")


def _long_closing_gaps(
    blocks: list[tuple[str, list[object]]],
    material: MaterialByEpisode,
    label_of: Callable[[str], str],
) -> list[str]:
    """逐集块看最后一段原声的末尾台词是否收在钩子标点上；无台词/无原料跳过。"""
    gaps: list[str] = []
    for episode_id, segments in blocks:
        originals = [
            segment for segment in segments if str(getattr(segment, "audio", "")) == "original"
        ]
        entry = material.get(episode_id)
        if not originals or entry is None:
            continue
        last = originals[-1]
        last_start = float(getattr(last, "start", 0.0))
        last_end = float(getattr(last, "end", 0.0))
        lines = [seg for seg in entry.asr if seg.start < last_end and seg.end > last_start]
        if not lines:
            continue
        tail = str(max(lines, key=lambda seg: (seg.end, seg.start)).text or "").strip()
        if tail and not tail.endswith(_LONG_HOOK_TAILS):
            gaps.append(label_of(episode_id))
    return gaps


def _audit_long_story(
    plan: PlanData, material: MaterialByEpisode | None, _episodes: Sequence[str] | None
) -> list[Finding]:
    """长剧情：连着放几集——按播出序不跳集、每集有导语、正文是原声、集尾落在钩子上。"""
    found: list[Finding] = []
    if not plan.timeline:
        return found

    def label_of(episode_id: str) -> str:
        entry = (material or {}).get(episode_id)
        return f"第{entry.number}集" if entry is not None else episode_id[:8]

    # 集块：同一个集只能有一段连续画面。回到前面用过的集 = 跳集，连播感立刻断。
    blocks: list[tuple[str, list[object]]] = []
    for segment in plan.timeline:
        if blocks and blocks[-1][0] == segment.episode_id:
            blocks[-1][1].append(segment)
        else:
            blocks.append((segment.episode_id, [segment]))
    seen = [episode_id for episode_id, _segments in blocks]
    interleaved = len(seen) != len(set(seen))
    if interleaved:
        repeated = next(ep for ep in seen if seen.count(ep) > 1)
        found.append(
            _fail(
                "MODE_LONG_EPISODE_INTERLEAVED",
                _FS("MODE_LONG_EPISODE_INTERLEAVED"),
                f"时间轴回到了{label_of(repeated)}：连播变成了跳集",
                fix_hint="长剧情每个集只能出现一段连续画面，集内按时间序推进",
            )
        )
    # L0 不跳集：集块之间必须按播出序连续推进（A→C 这种中间缺集会断因果）。
    if material is not None and not interleaved:
        numbers = [
            material[episode_id].number for episode_id, _segments in blocks
            if episode_id in material
        ]
        if len(numbers) == len(blocks):
            jumps = [
                f"第{prev}集→第{cur}集"
                for prev, cur in zip(numbers, numbers[1:], strict=False)
                if cur != prev + 1
            ]
            if jumps:
                found.append(
                    _fail(
                        "MODE_LONG_EPISODE_SKIPPED",
                        _FS("MODE_LONG_EPISODE_SKIPPED"),
                        f"{'、'.join(jumps)} 跳集或倒退：中间集不能直接跳过",
                        fix_hint="窗口只取同一部剧的连续集，按播出顺序一集接一集",
                    )
                )
    if len(set(seen)) < 2:
        found.append(
            _fail(
                "MODE_LONG_TOO_SHORT",
                _FS("MODE_LONG_TOO_SHORT"),
                "只连了一集：这条片和原声直出没有区别，撑不起「连着看」",
                fix_hint="窗口至少连 2 集（默认 3 集）",
            )
        )

    # 每个集块必须由导语开场：第二集开始观众不知道演到哪了，就会划走。
    missing = [
        label_of(episode_id)
        for episode_id, segments in blocks
        if not getattr(segments[0], "narration_id", None)
        or str(getattr(segments[0], "audio", "")) != "ducked"
    ]
    if missing:
        found.append(
            _fail(
                "MODE_LONG_INTRO_MISSING",
                _FS("MODE_LONG_INTRO_MISSING"),
                f"{'、'.join(missing)} 没有导语开场，观众接不上上一集",
                fix_hint="每个集块第一段应是压底导语段（ducked + narration_id）",
            )
        )

    without_original = [
        label_of(episode_id)
        for episode_id, segments in blocks
        if not any(str(getattr(s, "audio", "")) == "original" for s in segments)
    ]
    if without_original:
        detail = (
            "全片没有原声段"
            if len(without_original) == len(blocks)
            else f"{'、'.join(without_original)} 没有原声段"
        )
        found.append(
            _fail(
                "MODE_LONG_NO_ORIGINAL",
                _FS("MODE_LONG_NO_ORIGINAL"),
                f"{detail}：长剧情靠的是剧里的戏，不是旁白讲戏",
                fix_hint="正文应由各集冲突峰的原声段构成",
            )
        )

    # L2 建议：每集最后一段原声的末尾台词最好收在问句/感叹/省略这类悬念上。
    if material is not None:
        gaps = _long_closing_gaps(blocks, material, label_of)
        if gaps:
            found.append(
                _fail(
                    "MODE_LONG_NO_CLOSING_HOOK",
                    _FS("MODE_LONG_NO_CLOSING_HOOK"),
                    f"{'、'.join(gaps)} 集尾没停在悬念钩子上，观众缺乏追下一集的劲",
                    fix_hint="每集最后一段原声应落在问句/感叹/省略等悬念处",
                )
            )
    return found


_CHECKERS: dict[str, Callable[..., list[Finding]]] = {
    policy.name: checker
    for policy in mode_vocab.MODE_POLICIES
    if (checker := globals().get(policy.audit)) is not None
}


def audit_mode(
    plan: PlanData,
    *,
    material: MaterialByEpisode | None = None,
    episodes: Sequence[str] | None = None,
) -> ReviewReport:
    """按模式承诺的结构审查一条方案。

    ``material``：逐集台词原料，给到才能判「这段有没有台词」「窗是否切在句中」；
    ``episodes``：方案声明的取材集 id，给到才能判剧本驱动是否越界。
    两者缺省时对应判据跳过——不报「无法判定」的噪音。
    """
    findings: list[Finding] = []
    if not plan.timeline:
        findings.append(
            _fail(
                "MODE_EMPTY_TIMELINE",
                _FS("MODE_EMPTY_TIMELINE"),
                "时间轴为空：这条方案渲染出来是 0 秒的片",
                fix_hint="换角度重掷，或确认取材集有可用素材",
            )
        )
        return ReviewReport(target="mode", findings=findings)
    findings.extend(_common(plan))
    checker = _CHECKERS.get(plan.mode)
    if checker is not None:
        findings.extend(checker(plan, material, episodes))
    return ReviewReport(target="mode", findings=findings)


def apply(plan: PlanData, *, material: MaterialByEpisode | None = None,
          episodes: Sequence[str] | None = None) -> PlanData:
    """审查并把未通过项写进 ``plan.defects``（落库与方案卡都读这里）。"""
    rows = audit_mode(plan, material=material, episodes=episodes).defect_rows()
    if not rows:
        return plan
    return plan.model_copy(update={"defects": [*plan.defects, *rows]})
