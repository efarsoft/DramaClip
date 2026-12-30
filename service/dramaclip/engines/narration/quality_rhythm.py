"""Q5 节奏停滞的确定性建议判据。

这里只产出 L2：长动作/无对白段可能是有意留白，不能仅凭时间长度阻断导出。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.quality_limits import RHYTHM_GAP_S

RowFactory = Callable[..., dict[str, Any]]


def segment_has_spoken_information(segment: Any) -> bool:
    """该段是否承载解说或可核实的原声对白信息。

    原声戏即使没有 narration_id，只要带字幕，就仍在推进剧情；不能按无信息空窗处理。
    """
    if getattr(segment, "narration_id", None):
        return True
    return bool(str(getattr(segment, "subtitle_text", None) or "").strip())


def rhythm_rows(
    plan: PlanData,
    policy: Any,
    *,
    reason_code: str,
    row_factory: RowFactory,
) -> list[dict[str, Any]]:
    """输出时间轴上超过阈值没有新解说/对白信息的最长区间。"""
    if policy is None or not policy.tts or not plan.timeline:
        return []

    elapsed = 0.0
    last_info_at: float | None = None
    last_index = 0
    longest: tuple[float, int, int] | None = None

    for index, segment in enumerate(plan.timeline):
        start = elapsed
        elapsed += max(0.0, segment.end - segment.start)
        if not segment_has_spoken_information(segment):
            continue

        if last_info_at is None:
            if start > RHYTHM_GAP_S:
                longest = (start, 0, index)
        else:
            gap = start - last_info_at
            if gap > RHYTHM_GAP_S and (longest is None or gap > longest[0]):
                longest = (gap, last_index, index)

        last_info_at = elapsed
        last_index = index

    if last_info_at is not None:
        tail = elapsed - last_info_at
        if tail > RHYTHM_GAP_S and (longest is None or tail > longest[0]):
            longest = (tail, last_index, len(plan.timeline) - 1)

    if longest is None:
        return []

    gap, start_idx, end_idx = longest
    return [
        row_factory(
            reason_code,
            message=(
                f"节奏停滞：第 {start_idx + 1}–{end_idx + 1} 段之间 "
                f"{gap:.0f}s 无新解说或对白信息"
            ),
            location=f"timeline[{start_idx}]",
            fix_hint=(
                "在长动作/无对白停顿中补一句承接或判断，或压缩该段，"
                "让每 30–40 秒有新事实或变化"
            ),
            evidence=[f"连续 {gap:.0f}s 无解说/对白字幕（阈值 {RHYTHM_GAP_S:g}s）"],
            quality_level="L2",
            dimension="Q5",
        )
    ]
