"""D2 规则覆盖矩阵的守卫：数量只降不升，缺口必须为零。

2026-11-29 基线：31 条审查检查（hard 11 / soft 20），22 条生成规则 + 1 条参数化引用；
`numerals_cn` 明确归确定性后处理，不进提示词。
"""

from __future__ import annotations

from tools import rule_coverage


def test_no_generation_rule_is_unchecked() -> None:
    coverage = rule_coverage.scan()
    assert coverage.unchecked_rules == []


def test_no_check_quotes_a_missing_rule() -> None:
    coverage = rule_coverage.scan()
    assert coverage.unregistered_quotes == []
    assert coverage.unquoted_checks == []


def test_every_prompt_rule_is_placed_or_deterministic() -> None:
    coverage = rule_coverage.scan()
    assert coverage.unplaced_rules == []
    assert coverage.deterministic_rules == ["numerals_cn"]


def test_check_counts_only_go_down() -> None:
    coverage = rule_coverage.scan()
    assert len(coverage.checks) <= 31
    assert coverage.severity_counts.get("hard", 0) <= 11
    assert coverage.severity_counts.get("soft", 0) <= 20
