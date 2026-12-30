"""阈值收拢门禁：质量判据、原声窗容差与模式卡字数上限各自只有一个数字定义处。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dramaclip.engines.narration import (
    feasibility,
    flow_quality,
    flow_writer,
    layout,
    mode_meta,
    mode_templates,
    mode_vocab,
    modes_w5,
    pace,
    quality_gate,
    quality_limits,
    quality_rhythm,
    scene_selection,
)

NARRATION = Path(__file__).resolve().parents[3] / "dramaclip" / "engines" / "narration"

_SINGLE_HOME: dict[str, str] = {
    "HOOK_POWER_MIN": "quality_limits.py",
    "HOOK_HARD_MIN_POWER": "quality_limits.py",
    "CTA_PULL_MIN": "quality_limits.py",
    "RHYTHM_MIN": "quality_limits.py",
    "JUDGE_REJECT_BELOW": "quality_limits.py",
    "JUDGE_NOTE_BELOW": "quality_limits.py",
    "RHYTHM_GAP_S": "quality_limits.py",
    "SOURCE_FIT_TOL_S": "pace.py",
    "LABEL_MAX_CHARS": "mode_vocab.py",
    "DESC_MAX_CHARS": "mode_vocab.py",
}


def _numeric_assignments(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        is_number = isinstance(value, ast.Constant) and isinstance(value.value, (int, float))
        if not is_number or isinstance(value.value, bool):
            continue
        names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def test_shared_thresholds_have_one_numeric_home() -> None:
    numeric_by_file = {
        path.name: _numeric_assignments(path) for path in sorted(NARRATION.glob("*.py"))
    }
    for name, home in _SINGLE_HOME.items():
        owners = [file for file, names in numeric_by_file.items() if name in names]
        assert owners == [home], f"{name} 应在 {home} 定义一次，实际：{owners}"
    assert not any("_SOURCE_FIT_TOL_S" in names for names in numeric_by_file.values())


def test_consumers_reference_the_shared_thresholds() -> None:
    assert flow_quality.HOOK_POWER_MIN == quality_limits.HOOK_POWER_MIN == 7.0
    assert flow_quality.CTA_PULL_MIN == quality_limits.CTA_PULL_MIN == 5.0
    assert flow_quality.RHYTHM_MIN == quality_limits.RHYTHM_MIN == 5.0
    assert quality_rhythm.RHYTHM_GAP_S == quality_limits.RHYTHM_GAP_S == 45.0
    assert flow_writer.JUDGE_REJECT_BELOW == quality_limits.JUDGE_REJECT_BELOW == 7.0
    assert flow_writer.JUDGE_NOTE_BELOW == quality_limits.JUDGE_NOTE_BELOW == 8.0
    assert not hasattr(quality_gate, "_HOOK_MIN_POWER")
    assert not hasattr(quality_gate, "_HOOK_HARD_MIN_POWER")
    assert mode_meta.LABEL_MAX_CHARS == mode_vocab.LABEL_MAX_CHARS == 20
    assert mode_meta.DESC_MAX_CHARS == mode_vocab.DESC_MAX_CHARS == 60
    for module in (layout, scene_selection, modes_w5, feasibility):
        assert not hasattr(module, "_SOURCE_FIT_TOL_S")
        assert not hasattr(module, "SOURCE_FIT_TOL_S")
    assert pace.SOURCE_FIT_TOL_S == 0.05


def test_mode_templates_label_desc_limits_follow_mode_vocab() -> None:
    limit_label = mode_vocab.LABEL_MAX_CHARS
    limit_desc = mode_vocab.DESC_MAX_CHARS
    label, desc = mode_templates.validate_label_desc(
        {"label": "名" * limit_label, "desc": "副" * limit_desc}
    )
    assert label == "名" * limit_label
    assert desc == "副" * limit_desc
    for fields in (
        {"label": "名" * (limit_label + 1)},
        {"label": "名", "desc": "副" * (limit_desc + 1)},
    ):
        with pytest.raises(ValueError):
            mode_templates.validate_label_desc(fields)
