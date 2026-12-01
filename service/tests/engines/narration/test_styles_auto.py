"""解说风格自动匹配：题材映射与手动优先。"""

from __future__ import annotations

import pytest

from dramaclip.engines.narration import styles


@pytest.mark.parametrize(
    ("genre", "expected"),
    [
        ("逆袭爽剧", "shuanggan"),
        ("复仇虐渣", "shuanggan"),
        ("甜宠言情", "sweet"),
        ("总裁豪门", "general"),
        ("家庭伦理", "emotional"),
        ("古装权谋", "immersive"),
        ("玄幻仙侠", "immersive"),
        ("悬疑推理", "suspense"),
        ("年代生活", "emotional"),
        ("乡村种田", "general"),
        ("女性成长", "inspiring"),
        ("萌宝亲情", "emotional"),
        ("中老年情感", "emotional"),
        ("都市职场", "general"),
        ("其他", "general"),
        ("", "general"),
        (None, "general"),
    ],
)
def test_auto_matches_genre(genre: str | None, expected: str) -> None:
    assert styles.resolve_style_id("auto", genre) == expected


def test_manual_choice_wins_over_auto() -> None:
    assert styles.resolve_style_id("comedy", "悬疑推理") == "comedy"
    assert styles.resolve_style_id("suspense", "甜宠言情") == "suspense"


def test_unknown_values_fall_back_to_general() -> None:
    assert styles.resolve_style_id("no-such-style", "悬疑推理") == "suspense"
    assert styles.resolve_style_id(None, None) == "general"


def test_auto_resolves_to_existing_builtin_styles() -> None:
    known = {style["style_id"] for style in styles.list_styles()}
    for genre in ("悬疑推理", "复仇虐渣", "甜宠言情", "古装权谋", "都市职场", "其他"):
        assert styles.resolve_style_id("auto", genre) in known


def test_new_styles_registered_in_library() -> None:
    known = {style["style_id"]: style for style in styles.list_styles()}
    assert "sweet" in known and known["sweet"]["name"] == "甜宠撒糖"
    assert "inspiring" in known and known["inspiring"]["name"] == "热血燃向"
    # 新风格自动进入 LLM 选题菜单（菜单由 list_styles 动态生成）
    assert all(style.get("directives") for style in known.values())
