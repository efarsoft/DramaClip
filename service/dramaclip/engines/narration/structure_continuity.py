"""结构连续性软诊断（B4）：只加软诊断、不进生成 prompt、不拦截。

作用对象：编排后的时间轴段（TimelineSegment 的有序序列，每段带
``audio`` 角色 original/narration/ducked、``episode_id``）。

三条软诊断（均 soft + 需人工，缺 audio 字段时按 original 缺省）：
- ``STRUCT_ORIGINAL_RUN``：连续 3 段以上原声无旁白——须确认旁白是否缺席；
- ``STRUCT_CROSS_EPISODE_BRIDGE``：跨集切换前后都是原声——确认无需桥接旁白；
- ``STRUCT_COLD_OPEN``：第一段非旁白钩子（冷开场），仅解说类模式的口径。

本模块不写盘、不改 plan、不阻断生成；产出 Finding 仅供审查报告汇总。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

_MIN_ORIGINAL_RUN = 3


def _seg_attr(seg: Any, *names: str, default: Any = None) -> Any:
    """从 dict 或对象段上按序取第一个非 None 字段。"""
    for name in names:
        value = seg.get(name) if isinstance(seg, dict) else getattr(seg, name, None)
        if value is not None:
            return value
    return default


def _original_runs(audio: list[str]) -> list[tuple[int, int]]:
    """返回连续 original 段的下标与长度（仅长度 ≥ _MIN_ORIGINAL_RUN）。"""
    runs: list[tuple[int, int]] = []
    i = 0
    while i < len(audio):
        if audio[i] == "original":
            j = i
            while j < len(audio) and audio[j] == "original":
                j += 1
            if j - i >= _MIN_ORIGINAL_RUN:
                runs.append((i, j - i))
            i = j
        else:
            i += 1
    return runs


def structure_continuity_findings(timeline: Any) -> list[Finding]:
    """对时间轴段序列做结构连续性软诊断，返回 Finding 列表。"""
    segs = list(timeline)
    audio = [str(_seg_attr(s, "audio", default="original") or "original") for s in segs]
    episodes = [str(_seg_attr(s, "episode_id", default="1") or "1") for s in segs]
    findings: list[Finding] = []

    # 一、连续原声无旁白
    runs = _original_runs(audio)
    findings.append(
        Finding(
            rule_id="STRUCT_ORIGINAL_RUN",
            layer="structure",
            severity=_FS("STRUCT_ORIGINAL_RUN"),
            passed=not runs,
            message=(
                "无连续原声段的长串"
                if not runs
                else "存在连续原声无旁白："
                + "；".join(f"段{idx}起{length}段" for idx, length in runs[:4])
                + "——须确认旁白是否缺席"
            ),
            location="timeline",
            needs_human=bool(runs),
        )
    )

    # 二、跨集切换前后都是原声
    bridges: list[str] = []
    for i in range(len(segs) - 1):
        if (
            episodes[i] != episodes[i + 1]
            and audio[i] == "original"
            and audio[i + 1] == "original"
        ):
            bridges.append(f"段{i}→{i + 1}（第{episodes[i]}集→第{episodes[i + 1]}集）")
    findings.append(
        Finding(
            rule_id="STRUCT_CROSS_EPISODE_BRIDGE",
            layer="structure",
            severity=_FS("STRUCT_CROSS_EPISODE_BRIDGE"),
            passed=not bridges,
            message=(
                "跨集切换均未前后保持原声"
                if not bridges
                else "跨集切换前后都是原声：" + "；".join(bridges[:4]) + "——须确认无需桥接旁白"
            ),
            location="timeline",
            needs_human=bool(bridges),
        )
    )

    # 三、冷开场：第一段非旁白钩子
    cold_open = bool(segs) and audio[0] != "narration"
    findings.append(
        Finding(
            rule_id="STRUCT_COLD_OPEN",
            layer="structure",
            severity=_FS("STRUCT_COLD_OPEN"),
            passed=not cold_open,
            message=(
                "第一段为旁白钩子（非冷开场）"
                if not cold_open
                else f"第一段为「{audio[0]}」而非旁白钩子——仅解说类模式适用，须人工确认"
            ),
            location="timeline",
            needs_human=cold_open,
        )
    )

    return findings
