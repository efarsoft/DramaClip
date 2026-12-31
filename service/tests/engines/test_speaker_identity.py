"""跨集说话人身份：对齐与命名的规则测试（纯函数，不碰库不碰模型）。"""

from __future__ import annotations

import numpy as np

from dramaclip.engines.analysis.speaker_identity import (
    DEFAULT_THRESHOLD,
    align,
    canonical_mapping,
    canonical_name,
    mapping_of,
    name_of,
    self_names,
    strong_names,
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


# 「我是 + 谓语」四例取自真机语料（2026-12-07）：两部剧里「我是/我叫」的硬匹配
# 只有「石头」是真名，其余全是表态。当时各只出现一次才没被写成人名。
_PREDICATE_LINES = [
    "对，我是被冤枉的。",
    "但这个冤枉，我是心甘情愿。",
    "我是个幸运的女人，能遇到修远和子衿两个男人。",
    "后面再不行，我叫王哥上八千八百八十八块的红包。",
]


def test_predicates_after_wo_shi_are_not_self_reports() -> None:
    assert self_names(_PREDICATE_LINES) == []
    rows = [{"episode_number": 1, "label": "角色A", "texts": _PREDICATE_LINES * 2}]
    assert strong_names(rows) == set()
    assert name_of(_PREDICATE_LINES * 2, []) == ""


def test_repeated_predicate_does_not_name_two_speakers() -> None:
    """同一句表态被两个角色各说两遍：门槛（硬自报 ≥2）照样够，所以必须靠词法闸挡。"""
    lines = ["我是不会走的。", "我是不会走。"]
    rows = [
        {"episode_number": 1, "label": "角色A", "texts": lines},
        {"episode_number": 1, "label": "角色B", "texts": lines},
    ]
    assert mapping_of(rows) == {}


# 2026-12-08 补漏：「我是想…」「我叫一声…」两个开头不含虚词、首字也不在谓语首字表里，
# 原先能当名字漏过去（「想问问」「一声大哥」）。
_MODAL_AND_QUANTIFIER_LINES = [
    "我是想问问你这事怎么办。",
    "我是想帮你，可我帮不上。",
    "我是答应你，可我做不到。",
    "我叫一声大哥，大哥你帮帮我。",
    "我叫一下张三。",
]


def test_modal_and_quantifier_openings_are_not_self_reports() -> None:
    assert self_names(_MODAL_AND_QUANTIFIER_LINES) == []
    rows = [{"episode_number": 1, "label": "角色A", "texts": _MODAL_AND_QUANTIFIER_LINES * 2}]
    assert strong_names(rows) == set()
    assert name_of(_MODAL_AND_QUANTIFIER_LINES * 2, []) == ""


def test_quantifier_rule_spares_real_names() -> None:
    assert self_names(["我叫一鸣，请多关照。", "我是二娃。"]) == ["一鸣", "二娃"]


def test_real_names_survive_the_tighter_rules() -> None:
    """真名不丢：三种自报形态都认，ASR 丢了逗号（名字后紧跟代词）也认。"""
    lines = ["我叫石头，你记着。", "我是石头。", "我石头，山东临沂人。", "我是石头你别怕。"]
    assert self_names(lines) == ["石头"]
    assert mapping_of([{"episode_number": 1, "label": "角色A", "texts": lines}]) == {
        "1|角色A": "石头",
    }


def test_four_character_name_is_kept_whole() -> None:
    assert self_names(["我是欧阳修文，请多指教。", "我叫欧阳修文。"]) == ["欧阳修文"]


def test_third_person_is_not_a_self_report() -> None:
    """「你不是石头」说的是别人；「我是苏婉清的老公」的说话人也不是苏婉清。"""
    assert self_names(["你不是石头。", "他不是石头。", "我是苏婉清的老公。"]) == []


def test_canonical_name_follows_alias_graph_without_cycle_failure() -> None:
    aliases = {"顾总": "顾晏辰", "晏辰": "顾晏辰", "顾晏辰": "顾总"}

    assert canonical_name("顾总", aliases) == "顾晏辰"
    assert canonical_name("晏辰", aliases) == "顾晏辰"
    # 环不能让解析死循环；至少返回一个非空名字。
    assert canonical_name("顾晏辰", aliases)


def test_canonical_mapping_normalizes_values_only() -> None:
    mapping = {"1|S01": "顾总", "2|S02": "苏婉清"}
    aliases = {"顾总": "顾晏辰"}

    assert canonical_mapping(mapping, aliases) == {
        "1|S01": "顾晏辰",
        "2|S02": "苏婉清",
    }
