"""A6 提示词快照：10 条可编辑提示词的默认文本逐字节锁定。

改提示词必须提交 fixture 的 diff——评审看的是「改了哪句话」，不是「测试为什么红了」。
覆盖（settings）不进快照：快照锁的是出厂默认，覆盖是用户数据。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines import llm_prompts

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "prompts"


@pytest.mark.parametrize(
    "spec", llm_prompts.SPECS, ids=lambda spec: spec.key.replace(".", "_")
)
def test_prompt_default_matches_fixture(spec: llm_prompts.PromptSpec) -> None:
    expected = (_FIXTURES / f"{spec.key}.txt").read_text(encoding="utf-8")
    assert spec.default == expected, (
        f"{spec.key} 的默认提示词已变；确认改动后更新 "
        f"tests/fixtures/prompts/{spec.key}.txt"
    )
