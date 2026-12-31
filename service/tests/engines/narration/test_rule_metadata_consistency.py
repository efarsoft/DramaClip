"""审查规则 id 的元数据一致性门禁。

同一条 ``rule_id`` 在 ``audit.py`` 与 ``copy_audit.py`` 里如果同时以两种
severity 出现（或挂到不同 layer），审查结论就会随「谁先跑到」漂移。这里从
源码 AST 静态收一遍 ``Finding(...)`` 的 id/layer/severity，锁住唯一口径：
CTA 这类「提示词可选、审查硬拦」的矛盾会在改代码时先在这里红。
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

from dramaclip.engines.exporter.verify_gate import ADVISORY
from dramaclip.engines.narration.rule_registry import (
    DYNAMIC_FINDING_IDS,
    FINDING_SEVERITY,
    RULES,
    finding_severity,
)

_AUDIT_SOURCES = (
    "audit.py",
    "cast_consistency.py",
    "copy_audit.py",
    "mode_audit.py",
    "quote_grounding.py",
    "structure_continuity.py",
    "raw_variants.py",
)
_NARRATION_DIR = (
    Path(__file__).resolve().parents[3] / "dramaclip" / "engines" / "narration"
)


def _constant_arg(call: ast.Call, index: int) -> str:
    if len(call.args) <= index:
        return ""
    arg = call.args[index]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    return ""


_SEVERITY_RANK = {"advisory": 0, "soft": 1, "hard": 2}


def _keyword(node: ast.Call, name: str) -> ast.expr | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _const_str(node: ast.expr | None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _severity_node(node: ast.expr | None) -> str:
    """解析等级实参：字面量、rule_registry 取值函数，其余算动态。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Call):
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        prefix = {
            "rule_severity": "rule",
            "finding_severity": "finding",
            "_FS": "finding",
        }.get(name)
        if prefix == "finding" and node.keywords:
            return "<dynamic>"
        if prefix:
            key = _constant_arg(node, 0)
            if key:
                return f"{prefix}:{key}"
    return "<dynamic>"


def _call_metadata(node: ast.Call) -> tuple[str, str, str] | None:
    if not isinstance(node.func, ast.Name):
        return None
    if node.func.id == "Finding":
        keyword_id = _keyword(node, "rule_id")
        if keyword_id is not None:
            rule_id = _const_str(keyword_id)
            layer = _const_str(_keyword(node, "layer"))
            severity = _severity_node(_keyword(node, "severity"))
            return (rule_id, layer, severity) if rule_id else None
        rule_id = _constant_arg(node, 0)
        if not rule_id:
            return None
        return rule_id, _constant_arg(node, 1), _severity_node(
            node.args[2] if len(node.args) > 2 else None
        )
    if node.func.id == "_fail":
        rule_id = _constant_arg(node, 0)
        if not rule_id:
            return None
        return rule_id, "structure", _severity_node(
            node.args[1] if len(node.args) > 1 else None
        )
    return None


def _static_finding_metadata() -> dict[str, set[tuple[str, str]]]:
    metadata: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for name in _AUDIT_SOURCES:
        tree = ast.parse((_NARRATION_DIR / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                found = _call_metadata(node)
                if found:
                    rule_id, layer, severity = found
                    metadata[rule_id].add((layer, severity))
    return metadata


def test_rule_ids_are_collected() -> None:
    assert len(_static_finding_metadata()) >= 30


def _resolved_severity(value: str) -> str:
    if value.startswith("rule:"):
        return RULES[value[5:]].severity
    if value.startswith("finding:"):
        return finding_severity(value[8:])
    return value


def test_finding_severities_live_in_registry() -> None:
    """审查调用点不手写等级；每个静态 finding 都在注册表里有且仅有唯一条目。"""
    metadata = _static_finding_metadata()
    static_ids: set[str] = set()
    dynamic_ids: set[str] = set()
    for rule_id, values in metadata.items():
        for _layer, severity in values:
            if severity == "<dynamic>":
                dynamic_ids.add(rule_id)
                continue
            assert severity == f"finding:{rule_id}", (rule_id, severity)
            static_ids.add(rule_id)
    assert static_ids == set(FINDING_SEVERITY), (
        sorted(static_ids ^ set(FINDING_SEVERITY))
    )
    assert dynamic_ids == set(DYNAMIC_FINDING_IDS), sorted(
        dynamic_ids ^ set(DYNAMIC_FINDING_IDS)
    )
    for value in FINDING_SEVERITY.values():
        assert value in _SEVERITY_RANK, value
    assert finding_severity("COPY_CTA_NOT_STANDALONE") == "soft"
    assert finding_severity("COPY_CTA_NOT_STANDALONE", glued=True) == "hard"


def test_each_rule_id_has_one_layer_and_severity() -> None:
    conflicts: dict[str, list[tuple[str, str]]] = {}
    for rule_id, values in _static_finding_metadata().items():
        resolved = {(layer, _resolved_severity(sev)) for layer, sev in values}
        if len(resolved) > 1:
            conflicts[rule_id] = sorted(resolved)
    assert conflicts == {}, f"同一 rule_id 出现互相矛盾的 layer/severity：{conflicts}"


def test_rule_registry_covers_conflict_rules() -> None:
    required = {
        "cta_three_part",
        "hook_concrete_contrast",
        "body_sensation_sparse",
        "safe_zone",
    }
    assert required <= set(RULES)
    for rule in RULES.values():
        assert rule.severity in {"hard", "soft", "advisory"}, rule.id


def test_rule_registry_finding_ids_exist() -> None:
    known_findings = set(_static_finding_metadata())
    advisory_keys = {key for key, _label in ADVISORY}
    for rule in RULES.values():
        for finding_id in rule.finding_ids:
            assert finding_id in known_findings | advisory_keys, (
                rule.id,
                finding_id,
            )


def test_rule_registry_severity_matches_findings() -> None:
    """注册表等级是该规则关联 finding 的最严等级；finding 不得比它更严。"""
    metadata = _static_finding_metadata()
    for rule in RULES.values():
        severities: list[str] = []
        for finding_id in rule.finding_ids:
            for _layer, severity in metadata.get(finding_id, set()):
                if severity == "<dynamic>":
                    continue
                resolved = _resolved_severity(severity)
                assert _SEVERITY_RANK[resolved] <= _SEVERITY_RANK[rule.severity], (
                    rule.id,
                    finding_id,
                    resolved,
                )
                severities.append(resolved)
        if severities:
            strictest = max(severities, key=_SEVERITY_RANK.__getitem__)
            assert strictest == rule.severity, (rule.id, strictest)


def test_rule_id_prefixes_match_layer_family() -> None:
    """``COPY_`` 只出在 copy 审查链，``FUND_``/``NARR_``/``STRUCT_`` 只出在剧本审查链。"""
    for rule_id, values in _static_finding_metadata().items():
        layers = {layer for layer, _sev in values if layer}
        if rule_id.startswith("COPY_"):
            assert layers <= {"copy", "fund_slot"}, (rule_id, layers)
        elif rule_id.startswith(("FUND_", "NARR_", "STRUCT_", "MODE_", "RAW_")):
            assert layers <= {"structure", "fund_base", "fund_full", "fund_slot"}, (
                rule_id,
                layers,
            )
