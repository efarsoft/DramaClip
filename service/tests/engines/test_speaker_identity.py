"""跨集说话人身份：对齐与命名的规则测试（纯函数，不碰库不碰模型）。"""

from __future__ import annotations

import numpy as np

from dramaclip.engines.analysis.speaker_identity import (
    DEFAULT_THRESHOLD,
    align,
    mapping_of,
    name_of,
)


def _vec(*values: float) -> list[float]:
    array = np.asarray(values, dtype="float32")
    return (array / float(np.linalg.norm(array))).tolist()


def _jitter(base: list[float], amount: float) -> list[float]:
    """同一个人不同集的声纹：方向接近、有噪声（不是同一个向量）。"""
    array = np.asarray(base, dtype="float32")
    noise = np.asarray([amount, -amount * 0.6, amount * 0.3], dtype="float32")
    merged = array + noise
    return (merged / float(np.linalg.norm(merged))).tolist()


def test_same_voice_across_episodes_merges_into_one_person() -> None:
    """同一演员换了标签也要归到一个人：第1集角色A、第9集角色B 是同一个人。"""
    base = _vec(1.0, 0.0, 0.0)
    rows = [
        {"episode_number": 1, "label": "角色A", "centroid": base, "seconds": 60.0},
        {"episode_number": 1, "label": "角色B", "centroid": _vec(0.0, 1.0, 0.0), "seconds": 30.0},
        {"episode_number": 9, "label": "角色B", "centroid": _jitter(base, 0.05), "seconds": 45.0},
        {"episode_number": 9, "label": "角色A", "centroid": _vec(0.0, 0.0, 1.0), "seconds": 20.0},
    ]
    persons = align(rows)
    assert persons[0] == persons[2], "第1集角色A 与第9集角色B 应是同一个人"
    assert persons[1] != persons[3], "不同的人不能并成一个"
    assert persons[0] != persons[1]


def test_alignment_is_order_independent_and_repeatable() -> None:
    base = _vec(1.0, 0.0, 0.0)
    rows = [
        {"episode_number": 1, "label": "角色A", "centroid": base, "seconds": 10.0},
        {"episode_number": 2, "label": "角色B", "centroid": _jitter(base, 0.04), "seconds": 12.0},
        {"episode_number": 3, "label": "角色A", "centroid": _vec(0.1, 1.0, 0.0), "seconds": 8.0},
    ]
    first = align(rows)
    shuffled = [rows[2], rows[0], rows[1]]
    second = align(shuffled)
    # 按行内容对齐比较：同一条数据必须落到同一个序号
    assert first[0] == second[1]
    assert first[1] == second[2]
    assert first[2] == second[0]


def test_unrelated_voices_stay_separate() -> None:
    rows = [
        {"episode_number": n, "label": label, "centroid": _vec(*base), "seconds": 30.0}
        for n, (label, base) in enumerate(
            [("角色A", (1.0, 0.0, 0.0)), ("角色B", (0.0, 1.0, 0.0)), ("角色C", (0.0, 0.0, 1.0))],
            start=1,
        )
    ]
    assert len(set(align(rows))) == 3


def test_threshold_boundary() -> None:
    """余弦刚好低于阈值不能并——门槛是产品口径，不能被浮点误差磨穿。"""
    base = _vec(1.0, 0.0, 0.0)
    slightly_below = _vec(1.0, np.tan(np.arccos(DEFAULT_THRESHOLD - 0.02)), 0.0)
    rows = [
        {"episode_number": 1, "label": "角色A", "centroid": base, "seconds": 30.0},
        {"episode_number": 2, "label": "角色A", "centroid": slightly_below, "seconds": 30.0},
    ]
    assert len(set(align(rows))) == 2


def test_self_introduction_twice_names_the_person() -> None:
    assert (
        name_of(
            ["我石头，山东临沂人。", "我叫石头，你记着。", "这钱你先拿着。"],
            ["石头：你傻不傻？"],
        )
        == "石头"
    )


def test_kind_address_is_not_a_name() -> None:
    """「大哥」「老板」被叫一百次也不是名字。"""
    assert name_of(["大哥：洗头不？", "老板：进来坐嘛。", "大哥，便宜点。"], []) == ""


def test_single_weak_evidence_stays_unnamed() -> None:
    """只出现过一次「我看看，」这种句子：不命名，留给统一编号。"""
    assert name_of(["我看看，这不太行。"], ["我看看：这不太行。"]) == ""


def test_tie_between_two_names_stays_unnamed() -> None:
    assert name_of(["我叫石头。", "我叫波子。"], []) == ""


def test_mapping_keys_are_episode_scoped_and_only_named() -> None:
    """映射键必须带集号；只写本集自己报过名的人，没证据的行不写键。"""
    base = _vec(1.0, 0.0, 0.0)
    rows = [
        {
            "episode_number": 1,
            "label": "角色A",
            "centroid": base,
            "seconds": 60.0,
            "texts": ["我叫石头，你记着。", "我是石头。"],
        },
        {
            "episode_number": 9,
            "label": "角色B",
            "centroid": _jitter(base, 0.05),
            "seconds": 30.0,
            "texts": ["这钱你先拿着。"],
        },
        {
            "episode_number": 9,
            "label": "角色A",
            "centroid": _vec(0.0, 1.0, 0.0),
            "seconds": 20.0,
            "texts": ["你是谁？"],
        },
    ]
    mapping = mapping_of(rows)
    assert mapping == {"1|角色A": "石头"}, "只写本集自报过的人；别人没提名字就不改名"


def test_mixed_cluster_never_merges_even_with_high_cosine() -> None:
    """真机坑：塌成「全员角色A」的簇心跟谁都能到 0.8。纯度不够就只给编号。"""
    base = _vec(1.0, 0.0, 0.0)
    rows = [
        {
            "episode_number": 1,
            "label": "角色A",
            "centroid": base,
            "seconds": 90.0,
            "seg_count": 81,
            "purity": 0.17,
        },
        {
            "episode_number": 9,
            "label": "角色A",
            "centroid": _jitter(base, 0.01),
            "seconds": 40.0,
            "seg_count": 11,
            "purity": 0.58,
        },
    ]
    persons = align(rows)
    assert persons[0] != persons[1], "混合簇不能当锚，也不能被并进去"


def test_clean_clusters_still_merge_and_tiny_roles_do_not() -> None:
    base = _vec(1.0, 0.0, 0.0)
    rows = [
        {
            "episode_number": 1,
            "label": "角色A",
            "centroid": base,
            "seconds": 60.0,
            "seg_count": 20,
            "purity": 0.55,
        },
        {
            "episode_number": 9,
            "label": "角色B",
            "centroid": _jitter(base, 0.02),
            "seconds": 30.0,
            "seg_count": 8,
            "purity": 0.52,
        },
        {
            "episode_number": 9,
            "label": "角色C",
            "centroid": base,
            "seconds": 3.0,
            "seg_count": 1,
            "purity": 0.55,
        },
    ]
    persons = align(rows)
    assert persons[0] == persons[1], "干净簇之间才允许跨集合并"
    assert persons[2] != persons[0], "只有一句的路人不能并进别人身上"


def test_loose_self_intro_alone_is_not_a_name() -> None:
    """「我全包了。」「我不是人。」也符合「我X，」——没有别人叫过，就不算名字。"""
    rows = [
        {
            "episode_number": 1,
            "label": "角色A",
            "centroid": _vec(1.0, 0.0, 0.0),
            "seconds": 20.0,
            "texts": ["我全包了。", "我不是人。"],
        }
    ]
    assert mapping_of(rows) == {}
