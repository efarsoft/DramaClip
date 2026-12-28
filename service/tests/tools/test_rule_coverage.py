"""D2 规则覆盖矩阵的守卫：数量只降不升，缺口必须为零。

2026-12-07 R5-7 基线：30 条审查检查（hard 9 / soft 21），8 条唯一硬规则；
`numerals_cn` 明确归确定性后处理，不进提示词。

2026-12-08 补账（本次只记账、不放宽）：`copy_audit` 相对 R5-7 基线多了三条检查，
都是真缺口、各查一种不同的病，合并只会丢覆盖，所以台账抬到 33/hard 11/hard_rules 10：

- `COPY_SENTENCE_LENGTH`：收尾一句一口气念不完（配音与字幕都兜不住）。
  2026-12-08 起只拦收尾槽，其余槽的长句不再算缺陷（业主：「字数不是太重要」）。
- `COPY_NUMERALS_RESIDUE`：中文化之后仍残留阿拉伯数字/百分号，配音必读错。
- `COPY_CTA_NOT_STANDALONE`：导看动作和剧情挤在同一句里（抽检 44/50 条压缩病句）。

纪律不变（再往上加要付代价）：新增一条检查之前，先说明它查的是哪一种**其它检查
查不到**的失败模式；说不清就是重复，应该合并而不是记账。
"""

from __future__ import annotations

from tools import rule_coverage

#: 2026-12-08 实测：33 条 / hard 11 / soft 21 / 唯一硬规则 10。
#: 2026-12-09 上调到 34 条 / soft 23：`audit._script_time_findings` 新增两条结构检查
#: （STRUCT_TIME_BOUNDS 段越集上界、STRUCT_SEGMENT_CROSSES_EPISODE 跨集段未声明），
#: 查的是「时间落在素材之外」与「跨了集却没标集号」两种此前没有任何检查覆盖的失败
#: 模式，不是既有 time_within_transcript 的重复——两条都引同一句 prompt 原文，是因为
#: 那条规则本身就分别约束「不许出界」和「跨集要交代」两件事。hard 未涨。
_MAX_CHECKS = 34
_MAX_HARD = 11
_MAX_SOFT = 23
_MAX_HARD_RULES = 10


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
    assert len(coverage.checks) <= _MAX_CHECKS
    assert coverage.severity_counts.get("hard", 0) <= _MAX_HARD
    assert coverage.severity_counts.get("soft", 0) <= _MAX_SOFT
    hard_rules = {
        check.quote_key or check.rule_id
        for check in coverage.checks
        if check.severity == "hard"
    }
    assert len(hard_rules) <= _MAX_HARD_RULES


def test_mode_audit_rules_match_policy_registry() -> None:
    coverage = rule_coverage.scan()
    assert coverage.unregistered_mode_rules == []
    assert coverage.unused_policy_rules == []
    assert coverage.policy_severity_mismatch == []
