"""OCR 人物线索聚合：保留证据，但绝不产出 speaker 归属。"""

from __future__ import annotations

from dramaclip.engines.analysis.character_clues import extract_project_clues


def _line(text: str, start: float = 0.0) -> dict:
    return {
        "source": "ocr",
        "attributed": False,
        "start": start,
        "end": start + 1.2,
        "text": text,
    }


def test_known_appellation_prefix_kept_with_one_evidence() -> None:
    clues = extract_project_clues([(5, [_line("嫂子：你来了", 12.0)])])

    assert len(clues) == 1
    clue = clues[0]
    assert clue["name"] == "嫂子"
    assert clue["basis"] == "subtitle_prefix"
    assert clue["confidence"] == "medium"
    assert clue["speaker_binding"] is False
    assert clue["episodes"] == [5]
    assert clue["first_seen"] == "第5集 12.0s"
    assert clue["evidence"] == [
        {
            "episode": 5,
            "start": 12.0,
            "end": 13.2,
            "kind": "subtitle_prefix",
            "text": "嫂子：你来了",
        }
    ]


def test_unknown_prefix_needs_repetition_to_avoid_sentence_start_noise() -> None:
    once = extract_project_clues([(1, [_line("结果：地基塌了")])])
    assert once == []

    repeated = extract_project_clues(
        [
            (1, [_line("周大强：谁让你们停工的", 3.0)]),
            (2, [_line("周大强：违约金照赔", 8.0)]),
        ]
    )
    assert len(repeated) == 1
    assert repeated[0]["name"] == "周大强"
    assert repeated[0]["basis"] == "subtitle_prefix"
    assert repeated[0]["confidence"] == "weak"
    assert repeated[0]["episodes"] == [1, 2]
    assert repeated[0]["count"] == 2


def test_pronoun_prefix_is_filtered() -> None:
    clues = extract_project_clues(
        [
            (1, [_line("你们：别走"), _line("你们：等等")]),
        ]
    )
    assert clues == []


def test_bare_appellation_needs_two_mentions_and_does_not_bind_speaker() -> None:
    clues = extract_project_clues(
        [
            (
                3,
                [
                    _line("经理，工期不能再拖了", 1.0),
                    _line("经理呢？让他出来", 9.0),
                ],
            )
        ]
    )

    assert [item["name"] for item in clues] == ["经理"]
    clue = clues[0]
    assert clue["basis"] == "appellation_frequency"
    assert clue["confidence"] == "weak"
    assert clue["speaker_binding"] is False
    assert len(clue["evidence"]) == 2


def test_prefix_line_does_not_double_count_same_appellation() -> None:
    clues = extract_project_clues([(1, [_line("嫂子：来了")])])

    assert len(clues) == 1
    assert clues[0]["count"] == 1
    assert clues[0]["basis"] == "subtitle_prefix"


def test_asr_and_attributed_lines_are_ignored() -> None:
    lines = [
        {"source": "asr", "attributed": True, "speaker": "S1", "text": "嫂子：来了"},
        {"source": "ocr", "attributed": True, "speaker": "1|S1", "text": "嫂子：来了"},
    ]
    assert extract_project_clues([(1, lines)]) == []


def test_evidence_is_deduped_and_limited() -> None:
    clues = extract_project_clues(
        [
            (
                1,
                [_line(f"经理：第{i + 1}句", float(i)) for i in range(5)],
            )
        ]
    )

    assert clues[0]["count"] == 5
    assert len(clues[0]["evidence"]) == 3
