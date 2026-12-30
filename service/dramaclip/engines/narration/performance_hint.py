"""回流建议：本剧历史哪类模式 / 母题在真实回流里中位完播最高。

只读、只建议不调权（既有纪律：回流数据只出建议，调权永远人拍板）。
原料与 export.publish_report 同源（exports_repo.list_publish_entries 的行）。

- 只统计 plays > 0 的条目；本剧样本不足 HINT_MIN_SAMPLES 时 sufficient=False，不给建议；
- 足够时按 mode / arc 各取中位完播最高的一组，各出一句人话；
- 规划提示词注入是可选的（设置 narration.performance_hint，默认关），只加一行参考。
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from dramaclip.engines.narration import story_arc
from dramaclip.engines.narration.mode_meta import DEFAULT_LABELS

#: 本剧有效回流条数低于此值不给建议（样本少时中位数也会被单条爆款带偏）。
HINT_MIN_SAMPLES = 3

_NOTE_ENOUGH = "只作参考、不自动调权；样本少时以人判断为准"
_NOTE_THIN = "本剧回流样本不足，攒够再给建议"


def _median(values: list[float]) -> float:
    return round(float(statistics.median(values)), 2)


def _best_group(
    entries: Sequence[Mapping[str, Any]], key: str, label_of: Callable[[str], str]
) -> dict[str, Any] | None:
    groups: dict[str, list[float]] = {}
    for row in entries:
        value = str(row.get(key) or "").strip()
        if not value:
            continue
        groups.setdefault(value, []).append(float(row.get("retention_pct") or 0))
    if not groups:
        return None
    value, vals = sorted(
        groups.items(), key=lambda kv: (-_median(kv[1]), -len(kv[1]), kv[0])
    )[0]
    return {
        "value": value,
        "label": label_of(value),
        "n": len(vals),
        "median_retention_pct": _median(vals),
    }


def _arc_label(arc_id: str) -> str:
    card = story_arc.card_of(arc_id)
    return card.name if card is not None else arc_id


def project_hint(
    entries: Sequence[Mapping[str, Any]],
    project_id: str,
    *,
    labels: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """本剧历史表现建议（纯函数）。返回结构与 export.performance_hint 的 result 同形。"""
    mode_labels = labels if labels is not None else DEFAULT_LABELS
    mine = [
        row
        for row in entries
        if str(row.get("project_id")) == str(project_id) and int(row.get("plays") or 0) > 0
    ]
    samples = len(mine)
    if samples < HINT_MIN_SAMPLES:
        return {
            "sufficient": False,
            "samples": samples,
            "min_samples": HINT_MIN_SAMPLES,
            "best_mode": None,
            "best_arc": None,
            "lines": [],
            "note": _NOTE_THIN,
        }
    best_mode = _best_group(mine, "mode", lambda v: str(mode_labels.get(v, v)))
    best_arc = _best_group(mine, "arc", _arc_label)
    lines: list[str] = []
    if best_mode is not None:
        lines.append(
            f"{best_mode['label']} 中位完播 {best_mode['median_retention_pct']}%"
            f"（n={best_mode['n']}）最高"
        )
    if best_arc is not None:
        lines.append(
            f"母题「{best_arc['label']}」 中位完播 {best_arc['median_retention_pct']}%"
            f"（n={best_arc['n']}）最高"
        )
    return {
        "sufficient": True,
        "samples": samples,
        "min_samples": HINT_MIN_SAMPLES,
        "best_mode": best_mode,
        "best_arc": best_arc,
        "lines": lines,
        "note": _NOTE_ENOUGH,
    }


def prompt_line(hint: Mapping[str, Any] | None) -> str:
    """规划提示词用的一行参考（只作参考，不是规则）；样本不足返回空串。"""
    if not hint or not hint.get("sufficient"):
        return ""
    lines = [str(line) for line in (hint.get("lines") or []) if str(line).strip()]
    if not lines:
        return ""
    return (
        "\n【历史回流参考（只作参考，不是规则，不改变任何判据）】本剧历史："
        + "；".join(lines)
        + "。"
    )
