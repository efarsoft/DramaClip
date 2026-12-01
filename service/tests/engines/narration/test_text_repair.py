"""D4 确定性修复的边界：只修机械可判的，修不干净留给硬闸。"""

from __future__ import annotations

from dramaclip.engines.narration.text_repair import (
    merge_duplicate_sentences,
    repair_narration,
    strip_meta_prefix,
)


def test_meta_prefix_is_stripped_only_with_separator() -> None:
    assert strip_meta_prefix("第三集，她当众撕了婚书。") == "她当众撕了婚书。"
    assert strip_meta_prefix("画面里，她攥紧了指节。") == "她攥紧了指节。"
    assert strip_meta_prefix("镜头一转，她跪在雨里。") == "她跪在雨里。"
    # 没有逗号/冒号的句中叙述不是框架，剥了会改语义，留给硬闸拒
    assert strip_meta_prefix("画面里拿锅") == "画面里拿锅"


def test_meta_prefix_never_returns_empty_text() -> None:
    assert strip_meta_prefix("画面里，") == "画面里，"


def test_duplicate_sentences_keep_the_first() -> None:
    assert merge_duplicate_sentences("她哭了。她哭了。他笑了。") == "她哭了。他笑了。"
    # 短句不做去重，避免把有意的重复当复读
    assert merge_duplicate_sentences("好。好。") == "好。好。"


def test_repair_runs_numerals_then_meta_then_dedup() -> None:
    assert repair_narration("第3集，她花了2,000斤米。她花了2,000斤米。") == "她花了两千斤米。"
