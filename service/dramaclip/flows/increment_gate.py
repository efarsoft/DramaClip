"""规划链的有效增量闸：LLM 判官调用、失败降级、报告挂载与 strict 重写。

判定与指标计算在 ``engines.narration.increment``；本模块只做编排：
- 档位 off / 无解说文本 / raw_clip 跳过；
- 判官不可用或失败 → untested 报告（不阻塞生成）；
- 报告挂到 ``plan.increment``，由落库层写 increment_json；
- strict 且判 fail 且给了重写回调时，带建议重写一轮并择优保留。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.engines.narration import background_pack, increment
from dramaclip.engines.narration.models import PlanData

RewriteFn = Callable[[PlanData, list[str]], PlanData]
_STATUS_RANK = {"ok": 3, "warn": 2, "untested": 1, "fail": 0}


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
    if (
        level == increment.LEVEL_STRICT
        and report.status == "fail"
        and rewrite is not None
        and str(settings.get("narration.rewrite_loop", "1")) == "1"
    ):
        hints = report.rewrite_hints[:4] or ["按有效增量自检建议补一句基于剧情的分析或主观点"]
        try:
            rewritten = rewrite(plan, hints)
            second = _check(
                notifier, rewritten, settings, level=level, pack_items=pack_items,
                source_context=source_context,
            )
            rewritten = rewritten.model_copy(update={"increment": second.to_json()})
            better = _STATUS_RANK.get(second.status, 0) > _STATUS_RANK.get(report.status, 0)
            same_more = (
                _STATUS_RANK.get(second.status, 0) == _STATUS_RANK.get(report.status, 0)
                and int(second.metrics.get("increment_units", 0))
                > int(report.metrics.get("increment_units", 0))
            )
            if better or same_more:
                plan = rewritten
                report = second
                notifier.log("info", "有效增量重写稿更优，采用重写稿")
            else:
                notifier.log("warning", "有效增量重写稿未更优，保留原稿")
        except Exception as exc:  # noqa: BLE001 - 重写失败保留原稿
            notifier.log("warning", f"有效增量重写失败保留原稿：{str(exc)[:120]}")
    if report is not None:
        plan = plan.model_copy(update={"increment": report.to_json()})
    return plan

