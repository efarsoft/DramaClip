"""copy_audit（逐槽文案审查）单测。

自 test_audit.py 拆出（拆分专项）：review_copy 已移出 audit 模块，
copy 审查的测试随之独立——脚本审查测试留在 test_audit.py。
"""

from __future__ import annotations

from dramaclip.engines.narration.copy_audit import review_copy


def test_review_copy_catches_missing_slot_and_meta() -> None:
    slots = [
        {"id": "s1", "task": "开场", "start": 0.0, "end": 12.5, "lines": "x"},
        {"id": "s2", "task": "点银两", "start": 24.0, "end": 38.0, "lines": "y"},
    ]
    bad_lines = [
        {"id": "s1", "text": "苏明月被当众羞辱，这镜头看得人牙痒。"},  # s2 漏 + 镜头
    ]
    rep = review_copy(bad_lines, slots)
    failed = {f.rule_id for f in rep.hard_fails}
    assert "COPY_COVER_ALL_IDS" in failed
    assert "COPY_NO_METANARRATIVE" in failed


def test_review_copy_good_passes() -> None:
    slots = [{"id": f"s{i}", "task": "t", "start": 0.0, "end": 5.0, "lines": "x"} for i in range(3)]
    lines = [{"id": f"s{i}", "text": "短句文案，无元叙述，声纹已换名。"} for i in range(3)]
    rep = review_copy(lines, slots)
    assert rep.passed


def test_review_copy_allows_long_lines() -> None:
    """行总长仍不设上限：长文案能否落下由 TTS 实测时长与布局决定。

    限的是一句的长度——同一段拆成多句短句即可，字数多不是问题。
    """
    long_line = "她当众撕了婚书。顾家没有一个人敢拦。他把协议捡起来又放下。" * 3
    report = review_copy(
        [{"id": "a", "text": long_line}], [{"id": "a"}], mode="full_narration"
    )
    assert report.passed
    assert all(f.rule_id != "COPY_LINE_CAP" for f in report.findings)


def test_review_copy_flags_sentence_that_cannot_be_spoken_in_one_breath() -> None:
    """只有收尾槽的长句算缺陷；其余槽的长句只记 meta（字数不是质量标准）。"""
    slots = [{"id": "s1", "task": "开场"}, {"id": "s2", "task": "收尾"}]
    one_long = "她当着全家人的面把那份写了三年的离婚协议撕得粉碎" * 2 + "。"
    ok = review_copy(
        [
            {"id": "s1", "text": one_long + "顾家没人敢拦。"},
            {"id": "s2", "text": "点击左下角看全集。"},
        ],
        slots,
    )
    hit = next(f for f in ok.findings if f.rule_id == "COPY_SENTENCE_LENGTH")
    assert hit.passed, "非收尾槽的长句不是缺陷"

    # 非收尾槽句句都长：仍然不报缺陷，但 meta 里要看得见最长句
    two_long = one_long + one_long
    report = review_copy(
        [{"id": "s1", "text": two_long}, {"id": "s2", "text": "点击左下角看全集。"}],
        slots,
    )
    hit = next(f for f in report.findings if f.rule_id == "COPY_SENTENCE_LENGTH")
    assert hit.passed, "语义与层次才是主线，字数不再挡交付"
    assert report.meta["longest_sentence"]["s1"] > 25

    # 同一句放到收尾槽：硬拦
    report = review_copy(
        [{"id": "s1", "text": "她把协议撕了。"}, {"id": "s2", "text": one_long}],
        slots,
    )
    hit = next(f for f in report.findings if f.rule_id == "COPY_SENTENCE_LENGTH")
    assert not hit.passed and hit.severity == "hard"
    assert hit.fix_hint


def test_review_copy_flags_numerals_that_survive_chinese_conversion() -> None:
    """中文读法过关；中文化后仍残留的符号=配音必读错，硬拦。"""
    ok = review_copy(
        [{"id": "a", "text": "两千斤的锅，八年，四十七块，百分之三十的股份。"}], [{"id": "a"}]
    )
    assert all(
        f.passed for f in ok.findings if f.rule_id == "COPY_NUMERALS_RESIDUE"
    )
    bad = review_copy(
        [{"id": "a", "text": "两千到三千~，你猜她拿了多少。"}], [{"id": "a"}]
    )
    hit = next(f for f in bad.findings if f.rule_id == "COPY_NUMERALS_RESIDUE")
    assert not hit.passed and hit.severity == "hard"


def test_review_copy_flags_cta_glued_to_plot_sentence() -> None:
    """导看动作必须单独成句：和剧情挤一句就是抽检里那 44 条压缩病句。"""
    slots = [{"id": "s1", "task": "开场"}, {"id": "s2", "task": "收尾"}]
    glued = review_copy(
        [
            {"id": "s1", "text": "她把协议撕了。"},
            {"id": "s2", "text": "撂话别办，温手珠账怎算看全集。"},
        ],
        slots,
    )
    hit = next(f for f in glued.findings if f.rule_id == "COPY_CTA_NOT_STANDALONE")
    assert not hit.passed and hit.severity == "hard"

    standalone = review_copy(
        [
            {"id": "s1", "text": "她把协议撕了。"},
            {"id": "s2", "text": "这笔账到底怎么算。点击左下角，免费观看全集。"},
        ],
        slots,
    )
    hit = next(f for f in standalone.findings if f.rule_id == "COPY_CTA_NOT_STANDALONE")
    assert hit.passed


def test_review_copy_skips_closing_checks_for_raw_clip() -> None:
    """纯剪辑零旁白：没有收尾槽，不拿收尾口径去判。"""
    report = review_copy([], [], mode="raw_clip")
    assert report.passed
    assert all(f.rule_id != "COPY_CTA_NOT_STANDALONE" for f in report.findings)
