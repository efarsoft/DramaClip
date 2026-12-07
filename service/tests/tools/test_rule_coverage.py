"""D2 规则覆盖矩阵的守卫：数量只降不升，缺口必须为零。

2026-12-07 R5-7 基线：30 条审查检查（hard 9 / soft 21），8 条唯一硬规则；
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
    assert coverage.severity_counts.get("hard", 0) <= 9
    assert coverage.severity_counts.get("soft", 0) <= 21
    hard_rules = {
        check.quote_key or check.rule_id
        for check in coverage.checks
        if check.severity == "hard"
    }
    assert len(hard_rules) <= 8
