"""B7：split_long_text 纯函数——句末优先、CJK 上限÷2.5、碎块折回、空块计数。

上限常量的依据（写在 text_split.py 注释里）：latin 500 ≈ 云端 TTS 单请求舒适区，
CJK 200 = 500/2.5（中文信息密度约为拉丁字母的 2.5 倍，等时长口径）。
"""

from __future__ import annotations

from dramaclip.engines.tts.text_split import (
    CJK_MAX_CHARS,
    LATIN_MAX_CHARS,
    SplitResult,
    split_long_text,
)


def test_caps_relation_is_latin_div_2_5() -> None:
    assert LATIN_MAX_CHARS == 500
    assert CJK_MAX_CHARS * 5 == LATIN_MAX_CHARS * 2  # 200 = 500 / 2.5


def test_short_text_returns_single_chunk_untouched() -> None:
    text = "就一句话。"
    chunks, dropped = split_long_text(text)
    assert chunks == [text]
    assert dropped == 0


def test_splits_at_sentence_endings() -> None:
    text = "第一句。第二句！第三句？"
    chunks, dropped = split_long_text(text, max_chars=4)
    assert chunks == ["第一句。", "第二句！", "第三句？"]
    assert dropped == 0


def test_clause_split_when_sentence_too_long() -> None:
    text = "前半句，后半句。"
    chunks, _ = split_long_text(text, max_chars=4)
    assert chunks == ["前半句，", "后半句。"]


def test_whitespace_split_keeps_words_intact() -> None:
    text = ("alpha beta gamma " * 40).strip()  # 679 字符，无句读
    chunks, _ = split_long_text(text)
    assert len(chunks) >= 2
    assert all(len(c) <= LATIN_MAX_CHARS for c in chunks)
    for chunk in chunks:
        assert set(chunk.split()) <= {"alpha", "beta", "gamma"}, "空白层必须先于硬切"


def test_hard_cut_when_nothing_else_works() -> None:
    text = "字" * 1200
    chunks, _ = split_long_text(text)
    assert len(chunks) == 6  # 1200 / CJK 上限 200
    assert all(len(c) <= CJK_MAX_CHARS for c in chunks)
    assert "".join(chunks) == text, "硬切也不许丢字"


def test_cjk_text_uses_halved_cap() -> None:
    text = "这是很长的中文文案。" * 60  # 600 字符，CJK 占比 100%
    chunks, _ = split_long_text(text)
    assert all(len(c) <= CJK_MAX_CHARS for c in chunks)
    assert len(chunks) == 3
    # 关掉 cjk_aware：同一文本按 latin 500 上限 → 块数更少
    latin_chunks, _ = split_long_text(text, cjk_aware=False)
    assert all(len(c) <= LATIN_MAX_CHARS for c in latin_chunks)
    assert len(latin_chunks) < len(chunks)


def test_latin_text_uses_full_cap() -> None:
    text = "word. " * 120  # 720 字符，CJK 占比 0
    chunks, _ = split_long_text(text)
    assert len(chunks) == 2
    assert all(len(c) <= LATIN_MAX_CHARS for c in chunks)


def test_punct_only_fragment_folds_into_neighbour() -> None:
    text = "一二三。！！！四五六。"
    chunks, _ = split_long_text(text, max_chars=4)
    assert chunks == ["一二三。！！！", "四五六。"]
    assert all(any(not _is_punct(c) for c in chunk) for chunk in chunks)


def _is_punct(char: str) -> bool:
    return not char.isalnum() and not char.isspace()


def test_leading_punct_only_fragment_folds_forward() -> None:
    text = "？？？一二三。四五六。"
    chunks, _ = split_long_text(text, max_chars=4)
    # 首块纯标点没有「上一块」可折回，必须并入下一块而不是独立成块
    assert chunks[0].startswith("？？？")
    assert chunks[0] != "？？？"


def test_blank_text_yields_no_chunks_and_counts_the_drop() -> None:
    assert isinstance(split_long_text("   "), SplitResult)
    chunks, dropped = split_long_text("   ")
    assert chunks == []
    assert dropped == 1, "空 chunk 必须丢弃并计数（调用方诚实报告的凭据）"
    chunks2, dropped2 = split_long_text("")
    assert chunks2 == []
    assert dropped2 == 1


def test_explicit_max_chars_overrides_language_cap() -> None:
    text = "这一段解说文案。" * 30  # 240 字符 CJK
    chunks, _ = split_long_text(text, max_chars=120)
    assert len(chunks) == 2
    assert all(len(c) <= 120 for c in chunks)
    assert "".join(chunks) == text


def test_content_preservation_across_mixed_text() -> None:
    text = "他说：「走吧。」然后转身离开，再也没有回头。" * 20
    chunks, dropped = split_long_text(text)
    assert dropped == 0
    assert "".join(chunks) == text


def test_closing_quote_stays_with_its_sentence() -> None:
    """「。」被预算劈开时，闭合引号必须回到前块。

    2026-12-09 核对现存文案：91 段里有 5 处块首挂着孤立「」」，TTS 会把它当一块
    独立文本推理（怪停顿，甚至把引号念出来）。
    """
    text = (
        "东湾仔把话撂在她面前：「你弟那两千块钱，靠你洗头洗到死也凑不够。」"
        "他掏出五百块定金，剩下一千五说往后补齐。"
    )
    chunks, _ = split_long_text(text, max_chars=32)
    assert all(not chunk.startswith(("」", "』")) for chunk in chunks), chunks
    assert any(chunk.endswith("凑不够。」") for chunk in chunks), chunks
    assert "".join(chunks) == text


def test_rebalance_moves_orphan_quotes_to_their_side() -> None:
    """归位只搬边界字符：右引号并回前块、左引号挪到后块，正文一字不动。

    私有函数直测：边界场景用 split_long_text 很难稳定构造，这里点名要归位本身。
    """
    from dramaclip.engines.tts.text_split import _rebalance_quotes

    fixed = _rebalance_quotes(["我说：「走吧。", "」他转身。", "走到门口，他又停住。"])
    assert fixed[0] == "我说：「走吧。」"
    assert fixed[1] == "他转身。"
    assert "".join(fixed) == "我说：「走吧。」他转身。走到门口，他又停住。"


def test_dialogue_splits_at_colon_when_over_budget() -> None:
    """超预算时引导语和引语各自起头，不粘成一块再从引语中间掐断。

    业主 2026-12-09 点名：`东湾仔把话撂在她面前：` / `「你弟那两千块钱……」`
    是断句要落的地方；原实现在逗号层切，会切成「引导语 + 半个引语」。
    """
    text = "东湾仔把话撂在她面前：「你弟那两千块钱，靠你洗头到死也凑不够。」"
    chunks, _ = split_long_text(text, max_chars=20)
    assert chunks[0] == "东湾仔把话撂在她面前：", chunks
    assert chunks[1].startswith("「"), chunks
    assert "".join(chunks) == text


def test_dialogue_stays_whole_when_budget_allows() -> None:
    """预算装得下就整句念完：少一个拼接点比「分得漂亮」更重要。"""
    text = "东湾仔把话撂在她面前：「你弟那两千块钱，靠你洗头到死也凑不够。」"
    chunks, _ = split_long_text(text, max_chars=48)
    assert chunks == [text]


def test_closing_quote_is_not_a_breakpoint_inside_a_sentence() -> None:
    """`把「……」原样扔回他脸上` 是一个整句：闭合引号后切就是拦腰砍断。"""
    text = "小敏把「就该在家带孩子、就该没收入」原样扔回陈旭脸上。"
    chunks, _ = split_long_text(text, max_chars=20)
    assert all(not chunk.endswith(("」", "』")) for chunk in chunks), chunks
    assert "".join(chunks) == text


def test_soft_target_splits_lead_in_dialogue_and_follow_up() -> None:
    """业主 2026-12-09 点名的正解：引导语 / 引语 / 后续各块，不粘成 30 字大块。

    `。」` 整体算句末（切点在引号之后），引导语在冒号处独立成块；软目标 24 字
    只用来少装，不允许把「引语 + 下一句」拼成一块。
    """
    text = (
        "东湾仔把话撂在她面前：「你弟那两千块钱，靠你洗头到死也凑不够。」"
        "他掏出五百块定金，剩下一千五说往后补齐，条件是从此姐姐随叫随到，做他的女人。"
    )
    chunks, _ = split_long_text(text, max_chars=48, target_chars=24)
    assert chunks == [
        "东湾仔把话撂在她面前：",
        "「你弟那两千块钱，靠你洗头到死也凑不够。」",
        "他掏出五百块定金，剩下一千五说往后补齐，",
        "条件是从此姐姐随叫随到，做他的女人。",
    ], chunks
    assert "".join(chunks) == text


def test_soft_target_keeps_closed_quote_inside_its_paragraph() -> None:
    """硬切兜底也不会把引语拆开：`36 度…他：「话」` 型段落的块边界落在冒号与句末。"""
    text = (
        "烧到三十九度还被喊去煮粥的女人，反手把整个家搬空了。"
        "陈旭站在客厅中央一遍遍拨号，听筒里只剩关机。"
        "他打给小敏，小敏在电话里堵他：「你先想清楚你自己做了什么。」"
    )
    chunks, _ = split_long_text(text, max_chars=48, target_chars=24)
    assert "他打给小敏，小敏在电话里堵他：" in chunks, chunks
    assert "「你先想清楚你自己做了什么。」" in chunks, chunks
    assert "".join(chunks) == text

