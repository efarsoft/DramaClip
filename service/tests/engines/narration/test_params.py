"""只读参数台（params.current_params）单测：值直接来自各模块常量，不复制。"""

from __future__ import annotations

from dramaclip.engines.narration import pace, params


def test_params_sheet_reads_live_constants() -> None:
    rows = params.current_params()
    keys = {row["key"] for row in rows}
    assert "pace.chars_per_second" in keys
    assert "overlap.limit" in keys
    assert "feasibility.tight_ratio" in keys
    pace_row = next(row for row in rows if row["key"] == "pace.chars_per_second")
    assert pace_row["value"] == pace.CHARS_PER_SECOND == 3.4
    table = params.format_table(rows)
    assert table.startswith("| 参数 | 当前值 | 单位 | 影响范围 | 出处 |")
    assert "3.4" in table
