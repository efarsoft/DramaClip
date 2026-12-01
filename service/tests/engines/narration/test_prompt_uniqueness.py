"""D11 规则唯一：同一条规则在同一份 system 提示词里只能出现一次。

- 精确重复：`RULE_TEXTS` 的原文在任一渲染快照里出现次数 ≤1；
- 近似重复：归一化后长度 ≥12 的句子，两两 Dice ≤0.85。

快照由 A6 固定输入生成；改提示词时先改快照，再让本测试守门。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

import pytest

from dramaclip.engines.narration.prompt_rules import RULE_TEXTS

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "prompts" / "rendered"
_SYSTEM = sorted(_FIXTURES.glob("*.system.txt"))
_STRIP = re.compile(r"[「」『』（）()【】\[\]：:，,、…—\-]|\s+")


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        for part in re.split(r"[。；;]", line):
            normalized = _STRIP.sub("", part)
            if len(normalized) >= 12:
                out.append(normalized)
    return list(dict.fromkeys(out))


@pytest.mark.parametrize("path", _SYSTEM, ids=lambda p: p.name)
def test_rule_text_appears_at_most_once(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for key, rule in RULE_TEXTS.items():
        assert text.count(rule) <= 1, f"{path.name} 里规则 {key} 重复出现"


@pytest.mark.parametrize("path", _SYSTEM, ids=lambda p: p.name)
def test_near_duplicate_sentences_are_blocked(path: Path) -> None:
    sentences = _sentences(path.read_text(encoding="utf-8"))
    for index, first in enumerate(sentences):
        for second in sentences[index + 1 :]:
            ratio = SequenceMatcher(None, first, second).ratio()
            assert ratio <= 0.85, (
                f"{path.name} 近似重复句 Dice={ratio:.2f}："
                f"{first[:30]} <> {second[:30]}"
            )
