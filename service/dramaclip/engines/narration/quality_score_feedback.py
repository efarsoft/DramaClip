"""终评分数回写后的质量反馈。

评分模块只产出排序信号和维度分；本模块决定是否把宽弱总分落成 L2 建议，并与钩子
复评一起合并进 defects。L2 不改变导出硬门禁。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration import mode_vocab, quality_limits
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.quality_gate import (
    REASON_HOOK_FAILED,
    REASON_HOOK_UNTESTED,
    REASON_SCORE_LOW,
    _drop_advisory_off,
    _hook_rows,
    _merge,
    _policy_of,
    _row,
    state_of_defects,
)

_SCORE_DIMENSION_LABELS: dict[str, str] = {
    "hook_power": "开场钩子",
    "rhythm": "节奏信息密度",
    "emotion_curve": "情绪曲线",
    "conflict_clarity": "冲突可懂度",
    "cta_pull": "收尾导看",
    "visual_potential": "画面潜力",
}
_SCORE_CORE_DIMENSIONS = (
    "hook_power",
    "rhythm",
    "emotion_curve",
    "conflict_clarity",
    "cta_pull",
)


def _numeric_score_dims(score_dims: Any) -> dict[str, float]:
    if not isinstance(score_dims, dict):
        return {}
    out: dict[str, float] = {}
    for key in _SCORE_DIMENSION_LABELS:
        value = score_dims.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        out[key] = float(value)
    return out


def _score_rows(
    plan: PlanData, score_dims: Any, score_total: Any
) -> list[dict[str, Any]]:
    """六维总分/宽弱面的 L2 提示。

    短剧评分由 LLM 按整稿给出，单维波动和一两个弱项不宜再制造硬门；只有总分明显
    偏低，或多个核心维度同时偏弱时，才提示人工复核。钩子等已有专项 L1 时由调用方
    跳过本行，避免同一问题重复刷屏。
    """
    dims = _numeric_score_dims(score_dims)
    if len(dims) < quality_limits.SCORE_MIN_DIMENSION_COVERAGE:
        return []

    total = (
        float(score_total)
        if isinstance(score_total, (int, float)) and not isinstance(score_total, bool)
        else None
    )
    weak_core = [
        key
        for key in _SCORE_CORE_DIMENSIONS
        if key in dims and dims[key] <= quality_limits.SCORE_WEAK_DIMENSION_MAX
    ]
    low_total = total is not None and total < quality_limits.SCORE_REVIEW_BELOW
    broad_weak = len(weak_core) >= quality_limits.SCORE_WEAK_DIMENSION_COUNT
    if not low_total and not broad_weak:
        return []

    causes: list[str] = []
    if low_total:
        causes.append(
            f"综合评分 {total:g} 低于复核线 {quality_limits.SCORE_REVIEW_BELOW:g}"
        )
    if broad_weak:
        labels = "、".join(_SCORE_DIMENSION_LABELS[key] for key in weak_core)
        causes.append(f"{len(weak_core)} 个核心维度同时偏弱（{labels}）")

    weak_evidence = [
        f"{_SCORE_DIMENSION_LABELS[key]}={dims[key]:g}"
        for key in _SCORE_DIMENSION_LABELS
        if key in dims and dims[key] <= quality_limits.SCORE_WEAK_DIMENSION_MAX
    ]
    if plan.mode in mode_vocab.DIALOGUE_DRIVEN_MODES:
        fix_hint = (
            "先确认时间轴选入了完整的原声冲突回合，删掉重复争执；旁白只补人物关系、"
            "因果和立场，不要把对白/对谈模式改成连续念稿。"
        )
    else:
        fix_hint = (
            "优先重选前 3 秒冲突和关键反转，压缩同构重复段落；每段都要推进新事实、"
            "情绪拐点或导看悬念。"
        )
    return [
        _row(
            REASON_SCORE_LOW,
            message="；".join(causes) + "，建议人工复核取材与编排",
            location="score",
            fix_hint=fix_hint,
            evidence=[
                *([f"score_total={total:g}"] if total is not None else []),
                *weak_evidence,
            ],
            quality_level="L2",
            dimension="overall",
        )
    ]


def apply_score_feedback(
    plan: PlanData, score_dims: Any, score_total: Any
) -> PlanData:
    """终评回写后更新钩子与综合分 L2；已有 L1 硬问题时不叠加综合分噪音。"""
    policy = _policy_of(plan.mode)
    hook_enabled = policy is None or policy.tts
    hook_rows = _hook_rows(plan, None, score_dims) if hook_enabled else []
    replace = {REASON_SCORE_LOW}
    if hook_enabled:
        replace |= {REASON_HOOK_FAILED, REASON_HOOK_UNTESTED}

    hard_present = state_of_defects(plan.defects) == "fail" or any(
        row.get("quality_level") == "L1" for row in hook_rows
    )
    score_rows = [] if hard_present else _score_rows(plan, score_dims, score_total)
    rows = [*hook_rows, *score_rows]
    return _merge(plan, replace, _drop_advisory_off(plan, rows))
