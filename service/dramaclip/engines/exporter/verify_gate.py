"""成片交付判据（0.2.8 V 线）：把成绩单折成「能交 / 不能交 / 哪些没测」。

为什么单独一层：`selfcheck` 管**度量与阈值**，这里管**结论与话术**。agent/CLI 只要
读 `ok` 与三张清单，不必自己解释每个字段；阈值一律从回执里取（`tolerance_s` /
`threshold_db` / `threshold_s` / `floor` / `limit_lu`），这里一个数都不写死——
「改阈值只改服务端」这句话才有代码支撑。

`pass=None` 不是失败：量不到（缺 OCR、缺目标、无方案）就写「未测」，但要**点明**，
不许当成通过。四项之外的 `caption_residue` 是恒 None 的影子项，不参与判定。

**劝告项（`ADVISORY`）与未测分开**：字幕安全区的遮罩是推断值、字幕又跟随源字幕带
不自动挪位，它进底部互动区只说明「预览可叠安全区确认」——这是劝告，不是没测，也不
影响 `ok` 与 CLI 退出码（五项硬判 + 安全区劝告）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dramaclip.engines.narration.rule_registry import RULES

#: 交片必须全绿的项目（四项交付徽章 + 响度复核）。
WATCHED: tuple[tuple[str, str], ...] = (
    ("duration", "时长达标"),
    ("narration", "含配音"),
    ("silence", "无静音段"),
    ("freeze", "无冻结帧"),
    ("loudness", "响度"),
)

#: 劝告项：只提示，不参与 `ok` 与退出码。安全区遮罩是推断值、字幕不自动挪位，
#: 判成「未测」会把能交的片拦死（五项硬判 + 安全区劝告）。
ADVISORY: tuple[tuple[str, str], ...] = tuple(
    (rule.id, rule.label)
    for rule in RULES.values()
    if rule.severity == "advisory" and rule.label
)


def _fmt(value: Any, unit: str = "") -> str:
    if isinstance(value, bool) or value is None:
        return "—"
    if isinstance(value, (int, float)):
        return f"{value:g}{unit}"
    return str(value)


def _item_detail(key: str, item: Mapping[str, Any]) -> str:
    if key == "duration":
        return (
            f"实测 {_fmt(item.get('measured_s'), 's')} / 预算 {_fmt(item.get('budget_s'), 's')}"
            f"（容差 ±{_fmt(item.get('tolerance_s'), 's')}）"
        )
    if key == "narration":
        if item.get("expected") == "none":
            return "免文案模式：有音轨即达标"
        return (
            f"旁白段 {_fmt(item.get('planned_segments'))} 条"
            f"（下限 {_fmt(item.get('floor'))} 条）、音轨 {'有' if item.get('has_audio') else '无'}"
        )
    if key == "silence":
        if item.get("reason"):
            return f"{item['reason']}（线 ≥{_fmt(item.get('threshold_db'), ' dB')}）"
        return (
            f"整片 mean {_fmt(item.get('mean_volume_db'), ' dB')}"
            f"（线 ≥{_fmt(item.get('threshold_db'), ' dB')}）"
        )
    if key == "freeze":
        if item.get("reason"):
            return f"{item['reason']}（线 <{_fmt(item.get('threshold_s'), 's')}）"
        return (
            f"最长静止 {_fmt(item.get('max_freeze_s'), 's')}"
            f"（线 <{_fmt(item.get('threshold_s'), 's')}）"
        )
    if key == "loudness":
        return (
            f"实测 {_fmt(item.get('measured_i'), ' LUFS')}"
            f" / 目标 {_fmt(item.get('target_i'), ' LUFS')}，"
            f"偏差 {_fmt(item.get('deviation_lu'), ' LU')}"
            f"（线 ≤{_fmt(item.get('limit_lu'), ' LU')}）"
        )
    if key == "safe_zone":
        return str(item.get("reason") or "字幕带底未进入平台互动区")
    return ""


def verdict(selfcheck: Mapping[str, Any] | None) -> dict[str, Any]:
    """成绩单 → 交付结论。`selfcheck=None` = 从未自检：既不算过也不算没过。

    `ok` 是「能不能交」的唯一布尔：没越界**且**没有未测项才为真——否则 CLI 退 0、`ok` 却是
    False 之类「一个问句两个答案」的事就会发生（本项目明令禁止第二套真相）。
    劝告项（`ADVISORY`）单列 `advisories`，不参与 `ok`、不进 `untested`。
    """
    if not selfcheck:
        return {
            "ok": False,
            "checked": [],
            "failed": [],
            "untested": [
                {"item": key, "label": label, "detail": "从未自检"}
                for key, label in WATCHED
            ],
            "advisories": [],
        }

    passed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    untested: list[dict[str, Any]] = []
    for key, label in WATCHED:
        raw = selfcheck.get(key)
        item: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        entry = {"item": key, "label": label, "detail": _item_detail(key, item)}
        flag = item.get("pass")
        if flag is True:
            passed.append(entry)
        elif flag is False:
            failed.append({**entry, "reason": item.get("reason")})
        else:
            untested.append(
                {**entry, "detail": str(item.get("reason") or entry["detail"] or "量不到")}
            )
    advisories: list[dict[str, Any]] = []
    for key, label in ADVISORY:
        raw = selfcheck.get(key)
        advisory_item = raw if isinstance(raw, Mapping) else None
        if advisory_item is None:
            advisories.append(
                {"item": key, "label": label, "detail": "无此读数（旧成绩单）", "pass": None}
            )
            continue
        advisories.append(
            {
                "item": key,
                "label": label,
                "detail": _item_detail(key, advisory_item),
                "pass": advisory_item.get("pass"),
            }
        )
    return {
        "ok": not failed and not untested,
        "checked": passed,
        "failed": failed,
        "untested": untested,
        "advisories": advisories,
    }


def describe(result: Mapping[str, Any]) -> list[str]:
    """自述语气的人话（CLI 与 agent 都照这几行念）：做了什么、缺了什么、能不能交。"""
    lines: list[str] = []
    checked = result.get("checked") or []
    if checked:
        lines.append("验了：" + "、".join(str(item["label"]) for item in checked))
    for item in result.get("failed") or []:
        lines.append(f"没过：{item['label']}——{item['detail']}")
    for item in result.get("untested") or []:
        lines.append(f"未测：{item['label']}——{item['detail']}（未测不算通过）")
    for item in result.get("advisories") or []:
        lines.append(
            f"劝告：{item['label']}——{item['detail']}（劝告项，不影响交付结论）"
        )
    if result.get("failed"):
        lines.append(f"结论：不能交（{len(result['failed'])} 项越界）")
    elif result.get("untested"):
        lines.append(
            f"结论：没发现越界，但有 {len(result['untested'])} 项未测——要交片得先把它们测出来"
        )
    else:
        lines.append("结论：可以交（验过的项目全部在界内）")
    return lines
