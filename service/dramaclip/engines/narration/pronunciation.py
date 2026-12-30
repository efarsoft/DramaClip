"""TTS 读音词典：把多音字/专名按项目级映射换成 TTS 会念对的口播文本。

项目设置键 `tts.pronunciation` 存 JSON 对象（原词 → 读法），例如
`{"重案": "众案", "行长": "航长"}`。替换只发生在进 TTS 前的口播文本上：
字幕与文案原文保持不变；缓存键吃替换后的文本，改词典即自动重合成受影响段。
"""

from __future__ import annotations

import json
import re
from typing import Any

from dramaclip.infra import config

PRONUNCIATION_KEY = config.PRONUNCIATION_KEY

#: 词典上限：足够覆盖一部剧的人名/多音字，又不会让单段文本替换退化成扫描风暴。
MAX_TERMS = 500
MAX_TERM_CHARS = 32
MAX_READING_CHARS = 64


def parse_pronunciation(raw: Any) -> dict[str, str]:
    """项目设置里的读音词典；缺失、损坏、形状不对一律空表，脏条目逐条忽略。"""
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        return {}
    lexicon: dict[str, str] = {}
    for key, value in parsed.items():
        term = str(key).strip()
        reading = str(value).strip()
        if not term or not reading or term == reading:
            continue
        if len(term) > MAX_TERM_CHARS or len(reading) > MAX_READING_CHARS:
            continue
        lexicon[term] = reading
        if len(lexicon) >= MAX_TERMS:
            break
    return lexicon


def lexicon_from_settings(settings: dict[str, Any] | None) -> dict[str, str]:
    """从合并后的 settings（全局 + 项目覆盖）取读音词典。"""
    if not settings:
        return {}
    return parse_pronunciation(settings.get(PRONUNCIATION_KEY))


def apply_pronunciation(text: str, lexicon: dict[str, str] | None) -> str:
    """按词典一次性替换：长词优先，替换结果不再参与下一轮（A→B、B→C 不连锁）。"""
    if not text or not lexicon:
        return text
    ordered = sorted(lexicon, key=lambda term: (-len(term), term))
    pattern = re.compile("|".join(re.escape(term) for term in ordered))
    return pattern.sub(lambda match: lexicon[match.group(0)], text)
