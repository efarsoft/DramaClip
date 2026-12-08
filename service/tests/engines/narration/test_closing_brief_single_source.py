"""收尾 brief 只有一份：各模式的收尾槽都必须由 story_contract.closing_brief 生成。

历史：同一句要求在 cross_narration / ultra_short_hook / dual_host_chat /
intro_narration 四处各抄一份，改一处忘三处，于是抽检包里同时出现「两句制」和
「一句 15 字」，模型拿到哪份就按哪份写。这条测试钉住结构与措辞的唯一来源。
"""

from __future__ import annotations

from dramaclip.engines.narration.story_contract import (
    CTA_SENTENCE,
    ROLE_BRIEFS,
    closing_brief,
)


def test_role_briefs_closing_is_the_shared_default() -> None:
    assert ROLE_BRIEFS["收尾引导"] == closing_brief()


def test_every_mode_closing_brief_carries_the_shared_structure() -> None:
    """各模式的措辞可以只换「第一句写什么」，结构句必须一字不差来自同一处。"""
    variants = [
        ROLE_BRIEFS["收尾引导"],
        closing_brief("留缺口，不超过十五字，禁止剧透最大反转"),
        closing_brief("给这部剧的狠点下定论（一句话，不铺陈）"),
        closing_brief(
            "撕开新的缺口（绝不剧透最大反转），缺口可升级为「代价式」",
            ban="禁止空喊关注/点赞/收藏",
        ),
        closing_brief("第一人称收尾，态度反转落定，留一个没说完的缺口"),
    ]
    for brief in variants:
        assert CTA_SENTENCE in brief
        assert "收尾写一到两句" in brief
        assert "中间用句号断开" in brief


def test_cta_sentence_is_not_reworded_in_one_mode() -> None:
    """换措辞只能换 crevice/ban，导看动作那段不许某模式另长一套。"""
    brief = closing_brief("任意第一句")
    assert brief.count(CTA_SENTENCE) == 1
    assert "十二字以内" in CTA_SENTENCE
    assert "可选" in CTA_SENTENCE, "CTA 非必填：措辞里必须写明不写也行"
