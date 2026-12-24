"""纯原片故事线的差异度评估（2026-12-23，回归看板/脚本共用口径）。

回答一个只靠「方案都出成功了」答不出的问题：同一批纯原片方案到底是不是彼此
不同的作品，还是老毛病「同一部片换个名字出三条」。三项读数：

- 时间轴重叠率：两条方案共用秒数 / 并集秒数（与 plan_runner 重叠闸门同一把尺）；
- 场景重合率：两条方案取到的**窗**（集 + 起止）的 Jaccard（不看时长，只看选没选同一段）；
- 锚点撞车：两条方案的故事线是否共用同一个拍点引文（爆点/结尾/拍点）；
- 逐秒同片：重叠率高且时间轴序列完全一致——真重复，回归红灯。

纯函数，不碰 IO：脚本读库、单测直接喂 PlanData。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from dramaclip.engines.narration import overlap
from dramaclip.engines.narration.models import PlanData, Storyline


def _scene_keys(plan: PlanData) -> set[tuple[str, float, float]]:
    return {
        (segment.episode_id, round(float(segment.start), 1), round(float(segment.end), 1))
        for segment in plan.timeline
        if segment.end > segment.start
    }


def _timeline_seq(plan: PlanData) -> tuple[tuple[str, float, float], ...]:
    return tuple(
        (segment.episode_id, round(float(segment.start), 1), round(float(segment.end), 1))
        for segment in plan.timeline
    )


def _anchor_keys(storyline: Storyline | None) -> set[str]:
    """故事线锚点：爆点/结尾/拍点的 (集号, 引文归一) ——撞车 = 两条线讲同一拍。"""
    if storyline is None:
        return set()
    keys: set[str] = set()
    beats = [*storyline.beats]
    if storyline.climax is not None:
        beats.append(storyline.climax)
    if storyline.ending is not None:
        beats.append(storyline.ending)
    for beat in beats:
        quote = "".join(str(beat.quote or "").split())
        if quote:
            keys.add(f"第{int(beat.episode)}集:{quote}")
    return keys


@dataclass(frozen=True)
class PairDiff:
    left: str
    right: str
    timeline_overlap: float
    scene_overlap: float
    shared_anchors: tuple[str, ...]
    same_edit: bool


@dataclass(frozen=True)
class PlanSummary:
    name: str
    promo_task: str
    segments: int
    duration_s: float
    has_storyline: bool
    anchor_count: int


@dataclass(frozen=True)
class BatchDiversity:
    plans: tuple[PlanSummary, ...]
    pairs: tuple[PairDiff, ...]
    distinct_timelines: int
    max_timeline_overlap: float
    max_scene_overlap: float
    anchor_crashes: tuple[PairDiff, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        """没有两条方案逐秒同片（含只有一条/空批也算通过，由调用方决定是否评估）。"""
        return not any(pair.same_edit for pair in self.pairs)


def evaluate_batch(
    plans: Sequence[tuple[str, PlanData]],
) -> BatchDiversity:
    """评估一批（或一组）纯原片方案的差异度。"""
    summaries: list[PlanSummary] = []
    keys_by_plan: list[set[tuple[str, float, float]]] = []
    seqs: list[tuple[tuple[str, float, float], ...]] = []
    anchors_by_plan: list[set[str]] = []
    for name, plan in plans:
        summaries.append(
            PlanSummary(
                name=name,
                promo_task=str(plan.promo_task or ""),
                segments=len(plan.timeline),
                duration_s=round(
                    sum(max(0.0, float(seg.end) - float(seg.start)) for seg in plan.timeline), 2
                ),
                has_storyline=plan.storyline is not None,
                anchor_count=len(_anchor_keys(plan.storyline)),
            )
        )
        keys_by_plan.append(_scene_keys(plan))
        seqs.append(_timeline_seq(plan))
        anchors_by_plan.append(_anchor_keys(plan.storyline))

    pairs: list[PairDiff] = []
    for i in range(len(plans)):
        for j in range(i + 1, len(plans)):
            left_plan = plans[i][1]
            right_plan = plans[j][1]
            timeline_ratio = round(overlap.overlap(left_plan, right_plan), 4)
            left_keys = keys_by_plan[i]
            right_keys = keys_by_plan[j]
            union = left_keys | right_keys
            scene_ratio = round(len(left_keys & right_keys) / len(union), 4) if union else 0.0
            shared_anchors = tuple(sorted(anchors_by_plan[i] & anchors_by_plan[j]))
            pairs.append(
                PairDiff(
                    left=plans[i][0],
                    right=plans[j][0],
                    timeline_overlap=timeline_ratio,
                    scene_overlap=scene_ratio,
                    shared_anchors=shared_anchors,
                    same_edit=bool(seqs[i] == seqs[j] and seqs[i]),
                )
            )
    anchor_crashes = tuple(pair for pair in pairs if pair.shared_anchors)
    return BatchDiversity(
        plans=tuple(summaries),
        pairs=tuple(pairs),
        distinct_timelines=len({seq for seq in seqs}),
        max_timeline_overlap=max((pair.timeline_overlap for pair in pairs), default=0.0),
        max_scene_overlap=max((pair.scene_overlap for pair in pairs), default=0.0),
        anchor_crashes=anchor_crashes,
    )


def format_report(label: str, result: BatchDiversity) -> str:
    """人读报告（脚本 stdout 用）：一段一个批次。"""
    lines = [
        f"== {label} ==",
        f"方案数 {len(result.plans)} | 互异时间轴 {result.distinct_timelines}"
        f" | 最大时间轴重叠率 {result.max_timeline_overlap:.0%}"
        f" | 最大场景重合率 {result.max_scene_overlap:.0%}"
        f" | {'通过' if result.ok else '红灯：出现逐秒同片'}",
    ]
    for summary in result.plans:
        task = summary.promo_task or "未指定形态"
        storyline = f"故事线{summary.anchor_count}拍点" if summary.has_storyline else "无故事线"
        lines.append(
            f"  - {summary.name} [{task}] {summary.segments}段"
            f"/{summary.duration_s:.1f}s · {storyline}"
        )
    for pair in result.pairs:
        line = (
            f"  · {pair.left} vs {pair.right}: 时间轴重叠 {pair.timeline_overlap:.0%}"
            f" / 场景重合 {pair.scene_overlap:.0%}"
        )
        if pair.same_edit:
            line += " / ⚠ 逐秒同片"
        lines.append(line)
    if result.anchor_crashes:
        lines.append("  锚点撞车：")
        for pair in result.anchor_crashes:
            anchors = "；".join(pair.shared_anchors[:3])
            lines.append(f"  ! {pair.left} vs {pair.right} 共用拍点 {anchors}")
    return "\n".join(lines)
