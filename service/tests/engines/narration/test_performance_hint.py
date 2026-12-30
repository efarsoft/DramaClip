"""回流建议（engines.narration.performance_hint）：样本门槛、中位择优、只建议不调权。"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration import performance_hint as hint


def _entry(export_id: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "export_id": export_id,
        "project_id": "p1",
        "project_name": "剧一",
        "mode": "full_narration",
        "arc": "revenge_ledger",
        "angle": "复仇",
        "duration_s": 60.0,
        "platform": "抖音",
        "plays": 1000,
        "retention_pct": 30.0,
    }
    return {**base, **over}


def test_thin_samples_give_no_advice() -> None:
    rows = [_entry("e1"), _entry("e2")]
    out = hint.project_hint(rows, "p1")
    assert out["sufficient"] is False
    assert out["samples"] == 2 and out["min_samples"] == hint.HINT_MIN_SAMPLES
    assert out["lines"] == [] and out["best_mode"] is None
    assert hint.prompt_line(out) == "", "样本不足不往提示词里塞参考"


def test_zero_plays_do_not_count() -> None:
    rows = [_entry("e1"), _entry("e2"), _entry("e3", plays=0), _entry("e4", plays=0)]
    out = hint.project_hint(rows, "p1")
    assert out["samples"] == 2
    assert out["sufficient"] is False


def test_other_projects_are_ignored() -> None:
    rows = [_entry("e1"), _entry("e2"), _entry("e3"), _entry("x1", project_id="p2")]
    out = hint.project_hint(rows, "p1")
    assert out["samples"] == 3
    assert out["sufficient"] is True


def test_best_mode_by_median_not_mean() -> None:
    # A 均值 45（被单条 95 拉高）但中位 20；B 中位 30。中位择优应选 B，均值择优会选 A。
    rows = [
        _entry("a1", mode="cross_narration", retention_pct=20),
        _entry("a2", mode="cross_narration", retention_pct=20),
        _entry("a3", mode="cross_narration", retention_pct=95),
        _entry("b1", mode="dialogue_narration", retention_pct=30),
        _entry("b2", mode="dialogue_narration", retention_pct=30),
        _entry("b3", mode="dialogue_narration", retention_pct=30),
    ]
    out = hint.project_hint(rows, "p1")
    assert out["best_mode"]["value"] == "dialogue_narration"
    assert out["best_mode"]["n"] == 3
    assert out["best_mode"]["median_retention_pct"] == 30.0


def test_best_arc_uses_human_name() -> None:
    rows = [
        _entry("e1", arc="revenge_ledger", retention_pct=50),
        _entry("e2", arc="revenge_ledger", retention_pct=52),
        _entry("e3", arc="underdog", retention_pct=30),
    ]
    out = hint.project_hint(rows, "p1")
    assert out["best_arc"]["value"] == "revenge_ledger"
    assert out["best_arc"]["label"] == "复仇清算"
    assert any("复仇清算" in line for line in out["lines"])


def test_lines_and_prompt_line_only_when_sufficient() -> None:
    rows = [_entry(f"e{i}") for i in range(3)]
    out = hint.project_hint(rows, "p1")
    assert out["sufficient"] is True
    assert out["lines"], "足够样本要出一句人话"
    line = hint.prompt_line(out)
    assert "历史回流参考" in line and "只作参考" in line


def test_custom_labels_override_default() -> None:
    rows = [_entry(f"e{i}") for i in range(3)]
    out = hint.project_hint(rows, "p1", labels={"full_narration": "自定义名"})
    assert out["best_mode"]["label"] == "自定义名"
