"""规则覆盖矩阵：谁在生成侧立了规矩，谁在审查侧真去查。

D2 的只读诊断工具，不改提示词、不改审查行为：
- **有生成无审查**：`prompt_rules` 里登记了原文，但 `audit` / `copy_audit` 没有任何
  `Finding` 用它当 `prompt_quote`——模型被要求遵守，却没有代码检查。
- **有审查无生成**：审查引用的 key 不在注册表，或引用了字面原文但注册表里没有。
- **无原文锚点**：`Finding` 没有 `prompt_quote`，违反时指不回是哪条提示词。

用法：
    python -m tools.rule_coverage
    python -m tools.rule_coverage --json
    python -m tools.rule_coverage --strict   # 有缺口就退出 1，供 CI 用
"""

from __future__ import annotations

import argparse
import ast
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from dramaclip.engines.narration.mode_vocab import MODE_POLICIES
from dramaclip.engines.narration.prompt_rules import DETERMINISTIC_RULES, RULE_TEXTS
from dramaclip.engines.narration.rule_registry import PROMPT_ONLY_RULES, RULES, finding_severity

_ROOT = Path(__file__).resolve().parents[1]
_AUDIT_FILES = (
    _ROOT / "dramaclip" / "engines" / "narration" / "audit.py",
    _ROOT / "dramaclip" / "engines" / "narration" / "copy_audit.py",
)
_MODE_AUDIT_FILE = _ROOT / "dramaclip" / "engines" / "narration" / "mode_audit.py"
_CHECK_ID = "Finding"


@dataclass(frozen=True)
class Check:
    """审查侧的一条 `Finding(...)` 定义。"""

    rule_id: str
    layer: str
    severity: str
    quote_key: str
    quote_literal: str
    source: str


@dataclass
class Coverage:
    checks: list[Check] = field(default_factory=list)
    unchecked_rules: list[str] = field(default_factory=list)
    unregistered_quotes: list[Check] = field(default_factory=list)
    unquoted_checks: list[Check] = field(default_factory=list)
    #: 注册表里出现、但没有任何提示词模板 `{key}` 占位的规则（排除确定性后处理）
    unplaced_rules: list[str] = field(default_factory=list)
    #: 明确交给确定性后处理、不进提示词的规则
    deterministic_rules: list[str] = field(default_factory=list)
    #: mode_audit 实际发出的规则 id → Finding severity
    mode_rules: dict[str, str] = field(default_factory=dict)
    #: mode_audit 发出但未在 ModePolicy 注册的规则 id
    unregistered_mode_rules: list[str] = field(default_factory=list)
    #: ModePolicy 已注册但 mode_audit 未发出的规则 id
    unused_policy_rules: list[str] = field(default_factory=list)
    #: ModePolicy 的 L0/L2 分级与 mode_audit severity 不一致
    policy_severity_mismatch: list[str] = field(default_factory=list)

    @property
    def severity_counts(self) -> dict[str, int]:
        return dict(Counter(check.severity for check in self.checks))


def _const(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _severity(node: ast.AST | None) -> str:
    """取等级实参：字面量或 rule_severity("key")，解析成最终等级。"""
    value = _const(node)
    if value:
        return value
    if isinstance(node, ast.Call) and node.args:
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        key = _const(node.args[0])
        if name == "rule_severity" and key in RULES:
            return RULES[key].severity
        if name in ("finding_severity", "_FS") and key:
            try:
                return finding_severity(key)
            except KeyError:
                return ""
    return ""


def _quote_of(call: ast.Call) -> tuple[str, str]:
    """从 `prompt_quote=` 取出 (注册 key, 字面原文)。"""
    for keyword in call.keywords:
        if keyword.arg != "prompt_quote":
            continue
        value = keyword.value
        if isinstance(value, ast.Subscript):
            slice_node = value.slice
            if isinstance(value.value, ast.Name) and value.value.id == "_RULES":
                return _const(slice_node), ""
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "render_quote"
            and value.args
        ):
            return _const(value.args[0]), ""
        return "", _const(value)[:80]
    return "", ""


def _scan_file(path: Path) -> list[Check]:
    module = ast.parse(path.read_text(encoding="utf-8"))
    checks: list[Check] = []
    for node in ast.walk(module):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != _CHECK_ID:
            continue
        quote_key, quote_literal = _quote_of(node)
        checks.append(
            Check(
                rule_id=_const(node.args[0]) if node.args else "",
                layer=_const(node.args[1]) if len(node.args) > 1 else "",
                severity=_severity(node.args[2]) if len(node.args) > 2 else "",
                quote_key=quote_key,
                quote_literal=quote_literal,
                source=path.name,
            )
        )
    return checks


def _scan_mode_rules() -> dict[str, str]:
    module = ast.parse(_MODE_AUDIT_FILE.read_text(encoding="utf-8"))
    rules: dict[str, str] = {}
    for node in ast.walk(module):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "_fail" or len(node.args) < 2:
            continue
        rule_id = _const(node.args[0])
        if rule_id.startswith("MODE_"):
            rules[rule_id] = _severity(node.args[1])
    return rules


def _prompt_sources() -> str:
    """生成侧源文件原文：规则占位 `{key}` 在 assemble 之前就在这些字符串里。"""
    names = ("scriptwriter.py", "copywriter.py", "flow_writer.py")
    return "\n".join(
        (_ROOT / "dramaclip" / "engines" / "narration" / name).read_text(encoding="utf-8")
        for name in names
    )


def scan() -> Coverage:
    checks = [check for path in _AUDIT_FILES for check in _scan_file(path)]
    quoted = {check.quote_key for check in checks if check.quote_key}
    registered = set(RULE_TEXTS)
    sources = _prompt_sources()
    coverage = Coverage(checks=checks)
    # 正向教学规则（PROMPT_ONLY_RULES）故意不写审查：不算「有生成无审查」缺口。
    coverage.unchecked_rules = sorted(set(RULE_TEXTS) - quoted - set(PROMPT_ONLY_RULES))
    coverage.unregistered_quotes = [c for c in checks if c.quote_key and c.quote_key not in registered]
    coverage.unquoted_checks = [c for c in checks if not c.quote_key and not c.quote_literal]
    coverage.deterministic_rules = sorted(DETERMINISTIC_RULES & set(RULE_TEXTS))
    coverage.unplaced_rules = sorted(
        key
        for key in RULE_TEXTS
        if "{" + key + "}" not in sources and key not in DETERMINISTIC_RULES
    )
    emitted = _scan_mode_rules()
    declared_l0 = {rule for policy in MODE_POLICIES for rule in policy.l0}
    declared_l1 = {rule for policy in MODE_POLICIES for rule in policy.l1_rules}
    declared_l2 = {rule for policy in MODE_POLICIES for rule in policy.l2}
    declared = declared_l0 | declared_l1 | declared_l2
    coverage.mode_rules = emitted
    coverage.unregistered_mode_rules = sorted(set(emitted) - declared)
    coverage.unused_policy_rules = sorted(declared - set(emitted))
    mismatches: list[str] = []
    for rule, severity in sorted(emitted.items()):
        if rule in declared_l0 and severity != "hard":
            mismatches.append(f"{rule}: L0 但 Finding severity={severity}")
        if rule in declared_l2 and severity != "soft":
            mismatches.append(f"{rule}: L2 但 Finding severity={severity}")
        if rule in declared_l1 and severity != "soft":
            mismatches.append(f"{rule}: L1 规则由质量门升级但 Finding severity={severity}")
    coverage.policy_severity_mismatch = mismatches
    return coverage


def _print_human(coverage: Coverage) -> None:
    print(f"审查检查 {len(coverage.checks)} 条：{coverage.severity_counts}")
    print(f"提示词注册规则 {len(RULE_TEXTS)} 条")
    print()

    def section(title: str, items: list[str]) -> None:
        print(f"{title}：{len(items)}")
        for item in items:
            print(f"  - {item}")

    section("有生成无审查", coverage.unchecked_rules)
    section(
        "审查引用不存在原文",
        [f"{c.rule_id} -> {c.quote_key or c.quote_literal}" for c in coverage.unregistered_quotes],
    )
    section("无原文锚点", [f"{c.rule_id}（{c.source}）" for c in coverage.unquoted_checks])
    section("注册但未进入任何提示词模板", coverage.unplaced_rules)
    section("确定性后处理（不进提示词）", coverage.deterministic_rules)
    section("模式审计规则未在 ModePolicy 注册", coverage.unregistered_mode_rules)
    section("ModePolicy 登记但 mode_audit 未发出", coverage.unused_policy_rules)
    section("ModePolicy 分级与 mode_audit severity 不一致", coverage.policy_severity_mismatch)
    print()
    if (
        coverage.unchecked_rules
        or coverage.unregistered_quotes
        or coverage.unquoted_checks
        or coverage.unregistered_mode_rules
        or coverage.unused_policy_rules
        or coverage.policy_severity_mismatch
    ):
        print("结论：有缺口，先补映射再谈加规则。")
    else:
        print("结论：规则级覆盖闭合；语义盲区（如指代/人物关系）不在这张表里。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rule-coverage", description="提示词规则 ↔ 审查检查覆盖矩阵")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--strict", action="store_true", help="有缺口时退出 1")
    args = parser.parse_args(argv)
    coverage = scan()
    if args.json:
        print(json.dumps(asdict(coverage), ensure_ascii=False, indent=1))
    else:
        _print_human(coverage)
    if args.strict and (
        coverage.unchecked_rules
        or coverage.unregistered_quotes
        or coverage.unquoted_checks
        or coverage.unregistered_mode_rules
        or coverage.unused_policy_rules
        or coverage.policy_severity_mismatch
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
