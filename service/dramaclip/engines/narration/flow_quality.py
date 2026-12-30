"""整篇线评审的定向重写裁决：Q1 钩子 / Q5 结尾与节奏。

总分低仍按整篇重写；单维低分只重写对应位置（hook / cta / rhythm），每维最多一次，
避免无限拒稿。评分未给维度或维度缺失时不判；CTA 为空时不要求补 CTA（CTA 可选）。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration.quality_limits import CTA_PULL_MIN, HOOK_POWER_MIN, RHYTHM_MIN

_DIM_FIELDS = (
    ("hook", "hook_power", HOOK_POWER_MIN),
    ("cta", "cta_pull", CTA_PULL_MIN),
    ("rhythm", "rhythm", RHYTHM_MIN),
)


def _dim(verdict: dict[str, Any], key: str) -> float | None:
    dims = verdict.get("dims")
    raw = dims.get(key) if isinstance(dims, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def _was_low(attempts: list[dict[str, Any]], key: str, threshold: float) -> bool:
    """此前是否已因该维度低分重写过（各维只重写一次，防死循环）。"""
    for item in attempts:
        judge = item.get("judge")
        raw = judge.get(key) if isinstance(judge, dict) else None
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        if float(raw) < threshold:
            return True
    return False


def judge_outcome(
    attempts: list[dict[str, Any]],
    verdict: dict[str, Any],
    *,
    has_cta: bool,
    reject_below: float,
    note_below: float,
    semantic_left: bool,
) -> dict[str, Any]:
    """返回 {trace, feedback, reject_by}；attempts 含当前轮（末项尚无 judge）。"""
    total = float(verdict.get("total") or 0.0)
    suggestion = str(verdict.get("suggestion") or "").strip()
    dims = {field: _dim(verdict, field) for _, field, _ in _DIM_FIELDS}
    trace: dict[str, Any] = {
        "total": total,
        "suggestion": suggestion,
        "tier": (
            "clean" if total >= note_below
            else ("note" if total >= reject_below else "reject")
        ),
    }
    for field, value in dims.items():
        if value is not None:
            trace[field] = value
    feedback = [f"- 评审建议：{suggestion}"] if suggestion else []
    low: set[str] = set()
    hook = dims["hook_power"]
    if hook is not None and hook < HOOK_POWER_MIN:
        low.add("hook")
        feedback.append(
            f"- 开头钩子力 {hook:g}/10 未到 {HOOK_POWER_MIN:g}："
            "只重写开场钩子（hook），第一句必须同时给出具体人物+处境/赌注+"
            "打破预期的悬念；正文事实、段序和 CTA 保持不动"
        )
    cta = dims["cta_pull"]
    if has_cta and cta is not None and cta < CTA_PULL_MIN:
        low.add("cta")
        feedback.append(
            f"- 收尾导看力 {cta:g}/10 未到 {CTA_PULL_MIN:g}："
            "只重写结尾 cta，停在未解悬念/情绪高点/观点落点，别总结升华，也别突然开新坑；"
            "正文与钩子保持不动"
        )
    rhythm = dims["rhythm"]
    if rhythm is not None and rhythm < RHYTHM_MIN:
        low.add("rhythm")
        feedback.append(
            f"- 节奏力 {rhythm:g}/10 未到 {RHYTHM_MIN:g}："
            "压缩连续复述与重复信息，让每 30–40 秒有一个新事实或新变化；"
            "关键事实与钩子保持不动"
        )
    reject_by = ""
    if total < reject_below and semantic_left:
        reject_by = "judge"
    elif semantic_left:
        for name, field, threshold in _DIM_FIELDS:
            if name in low and not _was_low(attempts[:-1], field, threshold):
                reject_by = name
                break
    return {"trace": trace, "feedback": feedback, "reject_by": reject_by}
