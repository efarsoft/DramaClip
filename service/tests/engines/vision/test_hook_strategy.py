"""#10 钩子两策略：prompt 显式标签 + parser 容忍旧分析缺字段。"""

from __future__ import annotations

from dramaclip.engines.vision import runtime


def test_prompt_offers_two_strategies() -> None:
    prompt = runtime._prompt_for(16)
    assert "视觉悖论" in prompt and "身份快照" in prompt
    assert "hook_strategy" in prompt


def test_parser_carries_valid_strategy() -> None:
    text = (
        '{"index": 1, "action": "她把婚书扔进火里", "mood": "决绝", '
        '"watch_score": 9, "hook_strategy": "视觉悖论"}'
    )
    frames = runtime.parse_descriptions(text, 1, 120.0)
    assert frames[0]["hook_strategy"] == "视觉悖论"


def test_parser_defaults_missing_or_invalid_to_none() -> None:
    missing = '{"index": 1, "action": "x", "mood": "y", "watch_score": 5}'
    invalid = (
        '{"index": 1, "action": "x", "mood": "y", "watch_score": 5, '
        '"hook_strategy": "悬念反问"}'
    )
    assert runtime.parse_descriptions(missing, 1, 120.0)[0]["hook_strategy"] == "无"
    assert runtime.parse_descriptions(invalid, 1, 120.0)[0]["hook_strategy"] == "无"


def test_hook_label_suffix() -> None:
    assert runtime.hook_label({"hook_strategy": "身份快照"}) == "（身份快照）"
    assert runtime.hook_label({"hook_strategy": "视觉悖论"}) == "（视觉悖论）"
    assert runtime.hook_label({"hook_strategy": "无"}) == ""
    assert runtime.hook_label({}) == ""
