"""规划链的有效增量闸：LLM 判官调用、失败降级、报告挂载与重写。

判定与指标计算在 ``engines.narration.increment``；本模块只做编排：
- 档位 off / 无解说文本 / raw_clip 跳过；
- 判官不可用或失败 → untested 报告（不阻塞生成）；
- 报告挂到 ``plan.increment``，由落库层写 increment_json；
- strict 判 fail 或出现连续 3 句以上纯复述时，带建议重写一轮并择优保留。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.narration import background_pack, increment, mode_vocab
from dramaclip.engines.narration.models import PlanData

RewriteFn = Callable[[PlanData, list[str]], PlanData]
_STATUS_RANK = {"ok": 3, "warn": 2, "untested": 1, "fail": 0}
_PUNCT_RE = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")
_RETELL_STREAK_MIN = 3


def transcript_from_material(material: Any) -> str:
    """把逐集 ASR 材料拼成依据核对上下文；坏条目跳过。"""
    if not material:
        return ""
    lines: list[str] = []
    try:
        entries = list(material.values()) if isinstance(material, dict) else list(material)
    except TypeError:
        return ""
    for entry in entries:
        for seg in getattr(entry, "asr", []) or []:
            text = str(getattr(seg, "text", "") or "").strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def transcript_from_inputs(episode_inputs: list[dict[str, Any]] | None) -> str:
    """把规划输入的逐集台词摘录拼成依据核对上下文。"""
    lines: list[str] = []
    for episode in episode_inputs or []:
        for seg in episode.get("segments") or []:
            text = str(seg.get("text") or "").strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _narration_of(plan: PlanData) -> str:
    return "\n".join(item.text for item in plan.narration_texts if str(item.text or "").strip())


def _duration_of(plan: PlanData) -> float:
    return sum(max(0.0, seg.end - seg.start) for seg in plan.timeline)


def _units_of(report: Any) -> list[Any]:
    raw = report.get("units") if isinstance(report, dict) else getattr(report, "units", None)
    return list(raw) if isinstance(raw, list) else []


def retell_streak_quotes(report: Any) -> list[str]:
    """报告里连续 3 个以上 plot_retell 单元的原句（定向重写靶子）。"""
    runs: list[str] = []
    current: list[str] = []

    def flush() -> None:
        nonlocal current
        if len(current) >= _RETELL_STREAK_MIN:
            runs.extend(current)
        current = []

    for unit in _units_of(report):
        if not isinstance(unit, dict):
            continue
        if str(unit.get("label") or "") == "plot_retell":
            quote = str(unit.get("quote") or "").strip()
            if quote:
                current.append(quote)
        else:
            flush()
    flush()
    return runs


def _norm(text: str) -> str:
    return _PUNCT_RE.sub("", str(text or ""))


def _is_template_plan(plan: PlanData) -> bool:
    """方案是否由非身份出片模板生成（模板卡才启用 advisory 连续复述定向重写，控成本）。"""
    snapshot = getattr(plan, "template_policy", None)
    if not isinstance(snapshot, dict):
        return False
    template_id = str(snapshot.get("template_id") or "")
    base = str(snapshot.get("base") or "")
    return bool(template_id and template_id != base)


def retell_streak_target_ids(plan: PlanData, report: Any) -> list[str]:
    """把连续复述原句映射到方案槽位 id，供规则族只重写这些槽（最多 6 槽）。"""
    quotes = retell_streak_quotes(report)
    if not quotes:
        return []
    slots = [(item.id, _norm(item.text)) for item in plan.narration_texts]
    ids: list[str] = []
    for quote in quotes:
        needle = _norm(quote)
        if not needle:
            continue
        for slot_id, text in slots:
            if needle in text or text in needle:
                if slot_id not in ids:
                    ids.append(slot_id)
                break
    return ids[:6]


#: 叙事代入型模式目标函数是代入与悬念，不是「观点密度」。
#: 增量报告照跑（可看），但不因「缺观点」触发定向重写——别把剧情推着往「边讲边评」走。
#: 对白驱动（DIALOGUE_DRIVEN_MODES）已在下面整个排除，这里补的是旁白主导的叙事模式。
_NARRATIVE_SUSPENSE_MODES = frozenset(
    {"cross_narration", "intro_narration", "inner_monologue"}
)


def _advisory_viewpoint_gap(report: increment.IncrementReport, plan: PlanData) -> bool:
    """评论型模式缺少主观点/增量句时，允许一次受限改稿。

    对白驱动模式的旁白承担的是转场和桥接，观点句占比天然偏低；其可懂度由复述门和
    原声完整性规则负责，不在此触发整篇重生成。叙事代入型模式同理（D3）。
    """
    if plan.mode in mode_vocab.DIALOGUE_DRIVEN_MODES:
        return False
    if plan.mode in _NARRATIVE_SUSPENSE_MODES:
        return False
    if report.level != increment.LEVEL_ADVISORY or report.status != "warn":
        return False
    rules = {
        str(issue.get("rule") or "")
        for issue in report.issues
        if isinstance(issue, dict)
    }
    return bool(rules & {"increment.low_units", "increment.no_thesis"})


def _check(
    notifier: Any,
    plan: PlanData,
    settings: dict[str, str],
    *,
    level: str,
    pack_items: list[dict[str, str]],
    source_context: str,
) -> increment.IncrementReport:
    narration = _narration_of(plan)
    try:
        client = increment.client_for(settings, site="有效增量")
        return increment.increment_check(
            narration,
            client,
            background_pack_items=pack_items,
            source_context=source_context,
            retell_passed=getattr(plan, "retell_passed", None),
            duration_s=_duration_of(plan),
            level=level,
            mode=plan.mode,
        )
    except Exception as exc:  # noqa: BLE001 - 增量自检是增益，失败降级不阻塞出片
        notifier.log("warning", f"有效增量自检跳过（{level}）: {str(exc)[:120]}")
        return increment.untested_report(level, str(exc)[:80])


def apply_increment_gate(
    notifier: Any,
    plan: PlanData,
    settings: dict[str, str],
    *,
    source_context: str = "",
    trace_dir: Path | None = None,
    rewrite: RewriteFn | None = None,
) -> PlanData:
    """在写稿/复述收口后运行有效增量自检并挂载报告。"""
    del trace_dir  # 保留参数位：调用方与选择性 trace 扩展同签名
    level = increment.level_of(settings)
    if level == increment.LEVEL_OFF or plan.mode == "raw_clip":
        return plan
    if not _narration_of(plan):
        return plan
    pack_items = background_pack.parse_pack(settings.get(background_pack.SETTINGS_KEY))
    report = _check(
        notifier, plan, settings, level=level, pack_items=pack_items,
        source_context=source_context,
    )
    plan = plan.model_copy(update={"increment": report.to_json()})
    metrics = report.metrics
    notifier.log(
        "info",
        f"有效增量自检：{report.status}（增量句 {metrics.get('increment_units', 0)}，"
        f"观点清晰度 {metrics.get('viewpoint_clarity', 0)}）",
    )
    streak = retell_streak_quotes(report)
    rewrite_loop = str(settings.get("narration.rewrite_loop", "1")) == "1"
    strict_fail = level == increment.LEVEL_STRICT and report.status == "fail"
    streak_rewrite = (
        bool(streak) and _is_template_plan(plan) and report.status in {"warn", "fail"}
    )
    viewpoint_rewrite = _advisory_viewpoint_gap(report, plan)
    should_rewrite = (
        rewrite is not None
        and rewrite_loop
        and (strict_fail or streak_rewrite or viewpoint_rewrite)
    )
    if should_rewrite and rewrite is not None:
        hints = list(report.rewrite_hints[:4])
        if streak:
            sample = "；".join(quote[:40] for quote in streak[:2])
            hints.insert(
                0,
                "连续复述段改成「剧情触发→判断/分析→回扣观点」，保留事实但不要逐句复述："
                + sample,
            )
        hints = hints[:5] or ["按有效增量自检建议补一句基于剧情的分析或主观点"]
        try:
            rewritten = rewrite(plan, hints)
            second = _check(
                notifier, rewritten, settings, level=level, pack_items=pack_items,
                source_context=source_context,
            )
            rewritten = rewritten.model_copy(update={"increment": second.to_json()})
            better = _STATUS_RANK.get(second.status, 0) > _STATUS_RANK.get(report.status, 0)
            same_rank = _STATUS_RANK.get(second.status, 0) == _STATUS_RANK.get(report.status, 0)
            more_units = (
                int(second.metrics.get("increment_units", 0))
                > int(report.metrics.get("increment_units", 0))
            )
            fewer_streak = len(retell_streak_quotes(second)) < len(streak)
            same_more = same_rank and (more_units or (fewer_streak and bool(streak)))
            if better or same_more:
                plan = rewritten
                report = second
                notifier.log(
                    "info",
                    "有效增量定向重写稿更优，采用重写稿"
                    f"（增量句 {metrics.get('increment_units', 0)}→"
                    f"{second.metrics.get('increment_units', 0)}）",
                )
            else:
                notifier.log("warning", "有效增量重写稿未更优，保留原稿")
        except Exception as exc:  # noqa: BLE001 - 重写失败保留原稿
            notifier.log("warning", f"有效增量重写失败保留原稿：{str(exc)[:120]}")
    if report is not None:
        plan = plan.model_copy(update={"increment": report.to_json()})
    return plan

