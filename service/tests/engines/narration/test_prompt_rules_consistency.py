"""提示词规则注册表的一致性门禁：占位符、死键与渲染结果三方对齐。

模板里的 ``{key}`` 靠字符串替换，写错 key 过去会静默留在提示词里（模型读到
字面占位符，等于悄悄丢一条规则）；注册表多一条没人引用的规则、模板引用了
已删除的规则，也都不会报错。这里把三类漂移钉死。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from dramaclip.engines.narration import (
    angles,
    audit,
    copy_limits,
    copywriter,
    flow_prompt,
    prompt_rules,
    rule_registry,
    scriptwriter,
)
from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS
from dramaclip.engines.narration.rule_registry import RULES

_NARRATION_DIR = Path(prompt_rules.__file__).resolve().parent
_SOURCE_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_DIRECT_LOOKUP = re.compile(r"(?:_RULES|RULE_TEXTS)\[[\"']([a-z_]+)[\"']\]")


def _referenced_rule_keys() -> set[str]:
    referenced: set[str] = set()
    for path in _NARRATION_DIR.rglob("*.py"):
        if path.name == "prompt_rules.py":
            continue
        source = path.read_text(encoding="utf-8")
        referenced.update(_SOURCE_PLACEHOLDER.findall(source))
        referenced.update(_DIRECT_LOOKUP.findall(source))
    return referenced


def test_every_rule_key_is_referenced_somewhere() -> None:
    """注册表里不留没人引用的死规则：删模板引用时顺手删规则。"""
    unused = sorted(set(RULE_TEXTS) - _referenced_rule_keys())
    assert unused == [], f"RULE_TEXTS 里有未被任何提示词/审查引用的规则：{unused}"


def test_deterministic_rules_exist_in_registry() -> None:
    assert set(RULE_TEXTS) >= prompt_rules.DETERMINISTIC_RULES


def test_direct_rule_lookups_reference_registered_keys() -> None:
    """``_RULES["..."]`` / ``RULE_TEXTS["..."]`` 写错 key 会在审查跑到那条时才炸。"""
    for path in sorted(_NARRATION_DIR.rglob("*.py")):
        if path.name == "prompt_rules.py":
            continue
        for key in _DIRECT_LOOKUP.findall(path.read_text(encoding="utf-8")):
            assert key in RULE_TEXTS, f"{path.name} 引用了未注册的规则：{key}"


def test_rule_registry_has_no_duplicate_literal_keys() -> None:
    """dict 字面量重复 key 会静默覆盖：AST 层保住旧那条没人看得见。"""
    tree = ast.parse((_NARRATION_DIR / "rule_registry.py").read_text(encoding="utf-8"))
    keys: list[str] = []
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        if any(isinstance(t, ast.Name) and t.id == "RULES" for t in targets):
            assert isinstance(node.value, ast.Dict)
            keys = [key.value for key in node.value.keys if isinstance(key, ast.Constant)]
    assert keys, "未找到 RULES 字面量"
    assert len(keys) == len(set(keys)), "RULES 存在重复字面量 key"
    assert set(keys) == set(RULES), "AST 收集的规则 key 与运行时不一致"


def test_registry_rule_texts_match_rendered_registry() -> None:
    """带原文的规则以注册表为准，运行时合并后的表必须逐字一致。"""
    for key, rule in RULES.items():
        if rule.text:
            assert RULE_TEXTS[key] == rule.text, key


def test_rule_texts_do_not_contain_placeholder_syntax() -> None:
    """规则原文自己不含 {key}，避免链式替换与渲染残留。"""
    for key, text in RULE_TEXTS.items():
        assert prompt_rules.unresolved_placeholders(text) == [], key


def test_rendered_prompts_have_no_unresolved_placeholders() -> None:
    rendered = {
        "scriptwriter.system_prompt": scriptwriter.system_prompt(),
        "copywriter.system_prompt": copywriter.system_prompt({}, "full_narration"),
        "copywriter.system_prompt(partial)": copywriter.system_prompt(
            {}, "full_narration", partial=True
        ),
        "flow_prompt.by_number": flow_prompt._flow_system(by_number=True),
        "flow_prompt.quote_chain": flow_prompt._flow_system(by_number=False),
        "angles._SYSTEM_PROMPT": angles._SYSTEM_PROMPT,
    }
    for name, text in rendered.items():
        leftover = prompt_rules.unresolved_placeholders(text)
        assert leftover == [], f"{name} 残留未替换占位符：{leftover}"


def test_assemble_rejects_unknown_placeholder() -> None:
    with pytest.raises(ValueError, match="not_a_rule"):
        prompt_rules.assemble("规则：{not_a_rule}")


def _by_rule(findings: list[Finding], rule_id: str) -> Finding:
    return next(finding for finding in findings if finding.rule_id == rule_id)


def test_rule_texts_reflect_copy_limits() -> None:
    """提示词原文里的配额数字由 copy_limits 生成，不是手抄。"""
    assert (
        f"至多{rule_registry.cn_count(copy_limits.QUESTION_ENDING_CAP)}个"
        in RULE_TEXTS["question_ending_cap"]
    )
    assert (
        f"至多完整点名{rule_registry.cn_count(copy_limits.CORE_MOTIF_CAP)}次"
        in RULE_TEXTS["core_motif_cap"]
    )


def test_suspense_quota_audit_matches_limit() -> None:
    cap = copy_limits.QUESTION_ENDING_CAP
    within = [{"text": f"第{i}句发生了什么？"} for i in range(cap)]
    over = [*within, {"text": "又多一句？"}]
    assert _by_rule(audit._narrative_texture_findings(within), "NARR_SUSPENSE_QUOTA").passed
    assert not _by_rule(audit._narrative_texture_findings(over), "NARR_SUSPENSE_QUOTA").passed


def test_core_motif_audit_matches_limit() -> None:
    cap = copy_limits.CORE_MOTIF_CAP
    within = [{"text": f"那三千两银子第{i}次出现。"} for i in range(cap)]
    over = [*within, {"text": "又是三千两银子。"}]
    assert _by_rule(audit._narrative_texture_findings(within), "NARR_IMAGE_QUOTA").passed
    assert not _by_rule(audit._narrative_texture_findings(over), "NARR_IMAGE_QUOTA").passed


def test_emotion_beat_window_matches_limit() -> None:
    window = copy_limits.EMOTION_BEAT_WINDOW
    flat = [{"text": f"第{i}段他走进屋里坐下。"} for i in range(window)]
    short = flat[:-1]
    assert _by_rule(audit._narrative_texture_findings(short), "NARR_EMOTION_BEAT").passed
    assert not _by_rule(audit._narrative_texture_findings(flat), "NARR_EMOTION_BEAT").passed


def test_phrase_monotony_run_matches_limit() -> None:
    run = copy_limits.PHRASE_MONOTONY_RUN
    heads = [{"text": "他走进屋里坐下"} for _ in range(run)]
    short = heads[:-1]
    assert audit._phrase_monotony_finding(short).passed is True
    assert audit._phrase_monotony_finding(heads).passed is False
