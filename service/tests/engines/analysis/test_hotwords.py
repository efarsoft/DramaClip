"""merge_extra：人工热词并入挖掘表——业主点名是最强信号，永远排最前。
cast_hints：字幕条派生的人物表候选称呼（转写只剩「角色A」时的合法写法）。
"""

from __future__ import annotations

from dramaclip.engines.analysis.hotwords import cast_hints, cast_terms, merge_extra
from dramaclip.engines.analysis.models import OcrSegment


def test_extra_leads_and_dedupes_mined() -> None:
    merged = merge_extra("锦衣卫 东厂 崇桢", "骆养性,王之心")
    assert merged == "骆养性 王之心 锦衣卫 东厂 崇桢"


def test_overlap_keeps_extra_position_not_mined_position() -> None:
    """同名词已在挖掘表：位置跟随 extra（人工点名优先），不重复出现。"""
    assert merge_extra("东厂 崇桢", "东厂 骆养性") == "东厂 骆养性 崇桢"


def test_all_separator_styles_accepted() -> None:
    """顿号/全角逗号/半角逗号/空格四种分隔都收。"""
    assert merge_extra("", "骆养性、王之心，崇祯,锦衣卫") == "骆养性 王之心 崇祯 锦衣卫"


def test_empty_extra_returns_mined_verbatim() -> None:
    """没配人工热词（或全是空白）：挖掘表原样透传，一个字都不动。"""
    assert merge_extra("锦衣卫 东厂", "") == "锦衣卫 东厂"
    assert merge_extra("锦衣卫 东厂", "，， 、 ") == "锦衣卫 东厂"
    assert merge_extra("", "") == ""


def _bar(text: str, start: float = 0.0) -> OcrSegment:
    return OcrSegment(start=start, end=start + 1.0, text=text)


def test_cast_hints_collects_appellations_from_dialogue() -> None:
    """字幕就是台词：里面喊过的称呼可直接当人物表写法（两次以上才算）。"""
    bars = [
        _bar("老公你怎么了"),
        _bar("老公我害怕"),
        _bar("妈妈"),
        _bar("儿子快跑"),
        _bar("儿子别动"),
    ]
    hints = cast_hints(bars)

    assert "老公" in hints and "儿子" in hints
    assert "妈妈" not in hints, "只出现一次：可能是噪声，不收"


def test_cast_hints_prefers_named_prefixes() -> None:
    """「苏晚：你放开我」这种带名字前缀的字幕：名字排在称呼前面。"""
    bars = [_bar("苏晚：你放开我"), _bar("苏晚：别过来"), _bar("老公救我"), _bar("老公")]
    hints = cast_hints(bars)

    assert hints[0] == "苏晚" and "老公" in hints


def test_cast_hints_ignores_non_cjk_prefix_and_empty() -> None:
    """冒号前不是 2-4 个汉字（如时间码）就不当人名；没有字幕条回空表。"""
    assert cast_hints([]) == []
    hints = cast_hints([_bar("00:12 你放开我"), _bar("00:15 别过来")])
    assert hints == []


# ---- cast_terms：单集台词的「剧里怎么喊人」（F4）-------------------------


def test_cast_terms_prefers_prefix_and_drops_pronouns() -> None:
    """冒号前缀是最强的叫法；代词做前缀（「你们：…」）不算称呼。"""
    texts = [
        "大哥：洗头不？",
        "大哥：进来坐嘛。",
        "老板：按摩不？",
        "你们：别走啊",
    ]
    terms = cast_terms(texts)

    assert terms[:2] == ["大哥", "老板"]
    assert "你们" not in terms


def test_cast_terms_counts_bare_appellation_twice() -> None:
    """不带冒号、但在台词里被喊两次以上的称呼也算本集叫法（一次可能是噪声）。"""
    terms = cast_terms(["老公我害怕", "老公你别走", "妈妈"])
    assert "老公" in terms
    assert "妈妈" not in terms


def test_cast_terms_is_pure_word_list_not_attribution() -> None:
    """只给词、不给归属：同一个人（同一段转写）冒出三个呼语就都留着——
    这正是聚簇把别人的台词并进来的真机样子，按前缀指认说话人必错。"""
    terms = cast_terms(["大哥：走的那天我磕了三个头", "老板：进来坐", "先生：您慢走"])
    assert set(terms) == {"大哥", "老板", "先生"}


def test_cast_terms_empty_when_no_names() -> None:
    assert cast_terms([]) == []
    assert cast_terms(["你走不走？", "我不走。"]) == []

