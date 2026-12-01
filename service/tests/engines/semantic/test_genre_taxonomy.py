"""题材单一真相源守卫：类目、边界、表达重点、默认风格必须齐备且一致。

新增或调整题材只改 ``engines/genre_taxonomy.py``；漏字段、漏风格会在这里红。
"""

from __future__ import annotations

from dramaclip.engines import genre_taxonomy
from dramaclip.engines.narration import styles
from dramaclip.engines.semantic import genre


def test_specs_are_complete_and_unique() -> None:
    names = [spec.name for spec in genre_taxonomy.GENRE_SPECS]
    assert len(names) == len(set(names)), "题材名重复"
    for spec in genre_taxonomy.GENRE_SPECS:
        assert spec.name and spec.boundary and spec.emphasis, f"{spec.name} 字段不全"
        assert spec.style_id, f"{spec.name} 缺默认风格"


def test_derived_views_match_specs() -> None:
    assert tuple(s.name for s in genre_taxonomy.GENRE_SPECS) == genre_taxonomy.GENRES
    assert set(genre_taxonomy.GENRE_EMPHASIS) == set(genre_taxonomy.GENRES)
    assert set(genre_taxonomy.GENRE_STYLE_MAP) == set(genre_taxonomy.GENRES)


def test_every_genre_has_emphasis_and_registered_style() -> None:
    known = {style["style_id"] for style in styles.list_styles()}
    for name in genre_taxonomy.GENRES:
        assert genre_taxonomy.genre_emphasis_block(name), f"{name} 没有表达重点"
        assert styles.resolve_style_id("auto", name) in known, f"{name} 没有落到已注册风格"


def test_classifier_prompt_names_every_genre() -> None:
    prompt = genre._SYSTEM_PROMPT
    for name in genre_taxonomy.GENRES:
        assert name in prompt, f"分类器提示词漏了 {name}"


def test_unknown_genre_is_not_injected() -> None:
    assert genre_taxonomy.genre_emphasis_block("武侠") == ""
    assert genre_taxonomy.genre_emphasis_block("") == ""


def test_keyword_fallback_covers_representative_market_types() -> None:
    cases = {
        "她重生成废物嫡女，一路逆袭打脸": "逆袭爽剧",
        "她要让当年陷害她的人血债血偿": "复仇虐渣",
        "先婚后爱，他每天都要抱抱": "甜宠言情",
        "总裁的隐婚妻竟是豪门千金": "总裁豪门",
        "婆婆争家产，儿媳被赶出娘家": "家庭伦理",
        "本宫怀了皇上的孩子，嫡女要争后位": "古装权谋",
        "她渡劫失败，落入宗门做丹药弟子": "玄幻仙侠",
        "警方顺着线索调查失踪案，真相反转": "悬疑推理",
        "七十年代知青回城，粮票换粮": "年代生活",
        "村里种地养猪，合作社收成翻倍": "乡村种田",
        "离婚后她决定独立，不再结婚": "女性成长",
        "宝宝发烧，单亲妈妈带娃去医院": "萌宝亲情",
        "退休老伴丧偶后再婚，广场舞结缘": "中老年情感",
        "公司项目竞标，老板逼她加班冲业绩": "都市职场",
    }
    for text, expected in cases.items():
        assert genre._classify_by_keywords(text) == expected, text
