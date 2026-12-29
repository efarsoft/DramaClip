"""规则原文装配：原文只住在 rule_registry，这里只做占位符替换。

模板里的 {key} 占位用注册表的 key → 原文表替换；遇到未注册占位符直接抛
ValueError，不再把写错或已改名的占位符原样交给模型。
"""

from __future__ import annotations

import re

from dramaclip.engines.narration.rule_registry import rule_texts

#: key → 规则原文（由注册表派生，不在这里另写第二份）。
RULE_TEXTS: dict[str, str] = rule_texts()

#: 不进生成提示词、由确定性后处理直接修的规则；审查仍保留作兜底。
#: 数字中文化在 scriptwriter / copywriter / flow_writer / pipeline 四处收口，
#: 再让模型「记得写中文」只会白占注意力，也挡不住它偶尔写成阿拉伯数字。
DETERMINISTIC_RULES: frozenset[str] = frozenset({"numerals_cn"})

#: 规则占位符的形状（小写 snake_case）；模型 JSON 示例的 {"key": ...} 不算。
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def unresolved_placeholders(text: str) -> list[str]:
    """返回文本里尚未替换的规则占位符 key（按首次出现顺序去重）。"""
    seen: list[str] = []
    for key in _PLACEHOLDER_RE.findall(text):
        if key not in seen:
            seen.append(key)
    return seen


def assemble(template: str) -> str:
    """{key} 占位 → 规则原文。不用 str.format：提示词含字面花括号。

    遇到注册表里没有的占位符直接抛 ValueError：占位符写错或规则改名时，
    过去会把 {key} 原样交给模型（等于悄悄少一条规则），现在在组装点报错。
    """
    for key, text in RULE_TEXTS.items():
        template = template.replace("{" + key + "}", text)
    leftover = unresolved_placeholders(template)
    if leftover:
        raise ValueError(f"提示词存在未注册的规则占位符：{', '.join(leftover)}")
    return template
