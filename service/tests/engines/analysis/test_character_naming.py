"""命名建议：呼语名字属于回应的受话人，自报才属于当前说话人；全剧强名兜底。"""

from __future__ import annotations

from dramaclip.engines.analysis.character_naming import (
    episode_votes,
    project_naming_suggestions,
)


def seg(speaker: str, text: str, start: float, end: float | None = None) -> dict:
    return {
        "speaker": speaker,
        "text": text,
        "start": start,
        "end": end if end is not None else start + 1.5,
    }


def test_episode_votes_attribute_vocative_to_replier() -> None:
    # 不经全剧门槛，直接验证归属动作：呼语票给回应者，自报票给说话人。
    lines = [
        seg("S01", "子瑶，你听我解释。", 0.0),
        seg("S02", "我不听。", 2.0),
        seg("S03", "我是顾晏辰。", 4.0),
    ]
    votes = episode_votes(1, lines)

    assert "子瑶" in votes["1|S02"]["candidates"]
    assert "子瑶" not in votes["1|S01"]["candidates"]
    assert "顾晏辰" in votes["1|S03"]["candidates"]


def test_vocative_replies_name_the_replier_and_caller_is_not_named() -> None:
    lines = []
    for turn in range(3):
        base = turn * 4.0
        lines.append(seg("S01", "子瑶，你听我解释。", base))
        lines.append(seg("S02", f"我不听，第{turn}次。", base + 2.0))

    result = project_naming_suggestions([(1, lines)])

    assert result["1|S02"]["name"] == "子瑶"
    assert result["1|S02"]["vocative_replies"] == 3
    assert any(item["kind"] == "vocative_reply" for item in result["1|S02"]["evidence"])
    # 喊人的 S01 不能因为说出「子瑶」或软自报形态的「解释」而被命名。
    assert "1|S01" not in result


def test_vocative_without_reply_is_not_guessed() -> None:
    lines = [
        seg("S01", "子瑶，你说话啊。", 0.0),
        seg("S01", "你不说话我就当默认了。", 2.0),
        seg("S03", "无关的人很久以后才开口。", 30.0),
    ]
    assert project_naming_suggestions([(3, lines)]) == {}


def test_repeated_self_report_names_current_speaker() -> None:
    lines = [
        seg("S01", "我是顾晏辰，今天来做鉴定。", 0.0),
        seg("S01", "我是顾晏辰，报告给我。", 4.0),
    ]
    result = project_naming_suggestions([(2, lines)])

    assert result["2|S01"]["name"] == "顾晏辰"
    assert result["2|S01"]["self_reports"] == 2
    assert result["2|S01"]["confidence"] == "high"


def test_self_report_plus_vocative_is_high_confidence() -> None:
    lines = [
        seg("S01", "我是顾晏辰。", 0.0),
        seg("S02", "顾晏辰，你终于肯说了。", 2.0),
        seg("S01", "这件事我查了很久。", 4.0),
    ]
    result = project_naming_suggestions([(5, lines)])
    assert result["5|S01"]["name"] == "顾晏辰"
    assert result["5|S01"]["confidence"] == "high"


def test_tied_names_for_one_label_are_withheld() -> None:
    lines = []
    for turn in range(3):
        base = turn * 8.0
        lines.extend(
            [
                seg("S01", "子瑶，你说。", base),
                seg("S02", "好。", base + 2.0),
                seg("S01", "晓彤，你也说。", base + 4.0),
                seg("S02", "嗯。", base + 6.0),
            ]
        )
    assert "7|S02" not in project_naming_suggestions([(7, lines)])


def test_same_label_across_episodes_keeps_separate_keys() -> None:
    per_episode = [
        (
            1,
            [
                seg("S01", "我是顾晏辰。", 0.0),
                seg("S01", "我是顾晏辰。", 3.0),
            ],
        ),
        (
            6,
            [
                seg("S01", "我是沈修远。", 0.0),
                seg("S01", "我是沈修远。", 3.0),
            ],
        ),
    ]
    result = project_naming_suggestions(per_episode)
    assert result["1|S01"]["name"] == "顾晏辰"
    assert result["6|S01"]["name"] == "沈修远"
