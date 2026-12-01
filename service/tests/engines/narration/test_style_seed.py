"""风格种子：同剧不同人声口差异化的解析/合并/存活三件套。

视频号「与已发表视频高度相似」限流的合规对策（业主 2026-12-01 立项）：
种子只管声口细节，不碰节拍（母题配方领地）、人称（基本功卡硬约束）、
称呼（真名映射领地）。
"""

from __future__ import annotations

import pytest

from dramaclip.engines.narration import style_seed


def test_resolve_random_pick_covers_space() -> None:
    """默认（空串）：随机抽取，id 都在抽样空间里，文本带倾向前缀。"""
    settings: dict[str, str] = {}
    seen: set[str] = set()
    for _ in range(40):
        seed_id, text = style_seed.resolve(settings)
        assert seed_id in style_seed.SEED_SPACE
        assert text.startswith(style_seed.SEED_PREFIX)
        assert style_seed.SEED_SPACE[seed_id] in text
        seen.add(seed_id)
    assert len(seen) >= 2, "40 次抽取只出一种声口——随机性坏了"


def test_resolve_pinned_is_deterministic() -> None:
    """钉死值：跨次复现同一声口（稳定哈希，不随进程随机化）。"""
    settings = {"narration.style_seed": "m0-baseline-fix"}
    first = style_seed.resolve(settings)
    for _ in range(5):
        assert style_seed.resolve(settings) == first
    # 不同钉值允许不同声口（不强制，但哈希要分散——全撞一个 id 就是伪分布）
    ids = {
        style_seed.resolve({"narration.style_seed": f"pin-{n}"})[0] for n in range(12)
    }
    assert len(ids) >= 3


def test_resolve_off_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """off：对拍基线侧，返回空——合并后指令串与无种子完全一致。"""

    def _boom(_seq: object) -> None:
        raise AssertionError("off 不该走到随机抽取")

    monkeypatch.setattr(style_seed.random, "choice", _boom)
    assert style_seed.resolve({"narration.style_seed": "off"}) == ("", "")
    assert style_seed.resolve({"narration.style_seed": "  off  "}) == ("", ""), (
        "两侧空白剥掉后再判关"
    )


def test_merge_keeps_both_sides() -> None:
    """合并：各占一行互不吞并；种子缺席回原指令串，指令缺席回种子。"""
    assert style_seed.merge("风格A要求", "种子B倾向") == "风格A要求\n种子B倾向"
    assert style_seed.merge("风格A要求", "") == "风格A要求"
    assert style_seed.merge("", "种子B倾向") == "种子B倾向"
    assert style_seed.merge("", "") == ""


def test_seed_space_never_touches_forbidden_dimensions() -> None:
    """红线自检：种子不许碰节拍/人称/称呼——那是三套既有机制的领地。"""
    forbidden = ("节奏", "节拍", "语速", "第一人称", "第二人称", "称呼")
    for text in style_seed.SEED_SPACE.values():
        for word in forbidden:
            assert word not in text, f"种子文本混入禁区词「{word}」：{text}"
