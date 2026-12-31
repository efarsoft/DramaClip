"""D4 确定性修复：能在送审前机器改掉的，不再花一次付费重写。

- 数字中文化：已有 `numerals.to_chinese_numerals`；
- 元叙述剥离：只剥句首的叙述框架（「第三集，」「画面里，」「镜头一转，」），
  剥完仍带「第X集/镜头/素材/转写/字幕」就交给硬闸拒；
- 重复句合并：同一段内完全复读的整句只留首次，跨槽复读仍由
  `copywriter._duplicate_issues` 检出并在严格轮次抛错（删掉会留下空槽，不能静默做）。

保守是刻意的：不做同义改写，不动句中指代。修不干净就让原硬闸接住。
"""

from __future__ import annotations

import re

from dramaclip.engines.narration.numerals import to_chinese_numerals

_META_PREFIX = re.compile(
    r"^\s*(?:"
    r"第[零〇一二三四五六七八九十百千两\d]+集(?:里|中)?"
    r"|画面(?:里|中)"
    r"|镜头(?:里|中|一转|切|给到)?"
    r"|素材(?:里|中)?"
    r"|转写(?:里|中)?"
    r"|字幕(?:里|中)?"
    r")\s*[，,：:]\s*"
)
_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_NORMALIZE = re.compile(r"[，。、；：！？…—,,.;:!?'\"「」『』（）()<>《》\s]+")


def strip_meta_prefix(text: str) -> str:
    """只剥句首、且后面紧跟逗号/冒号的叙述框架；剥空则原样返回交给硬闸。"""
    stripped = _META_PREFIX.sub("", text, count=1).strip()
    return stripped or text


def merge_duplicate_sentences(text: str) -> str:
    """段内整句复读只留首次；不足 3 字的短句不去重（「好。」不算复读）。"""
    pieces = _SENTENCE.findall(text)
    if len(pieces) < 2:
        return text
    kept: list[str] = []
    seen: set[str] = set()
    for piece in pieces:
        normalized = _NORMALIZE.sub("", piece)
        if len(normalized) >= 3 and normalized in seen:
            continue
        if normalized:
            seen.add(normalized)
        kept.append(piece)
    return "".join(kept)


def repair_narration(text: str) -> str:
    """出口统一修复：数字 → 句首元叙述 → 段内重复句。"""
    value = to_chinese_numerals(str(text or "").strip())
    value = strip_meta_prefix(value)
    return merge_duplicate_sentences(value)
