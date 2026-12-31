"""跨集称谓一致性软检查：转写外称谓与同姓多称谓。"""

from __future__ import annotations

from dramaclip.engines.narration import audit as A
from dramaclip.engines.narration.cast_consistency import cast_consistency_findings


def _segs(*texts: str) -> list[dict]:
    return [
        {"episode": 1, "start": float(i), "end": float(i) + 1, "text": text}
        for i, text in enumerate(texts)
    ]


def _transcript(*texts: str) -> list[dict]:
    return [{"episode": 1, "start": 0.0, "end": 1.0, "text": text} for text in texts]


def test_supported_title_passes() -> None:
    finding = cast_consistency_findings(
        _segs("顾总把离婚协议摔在桌上。"), _transcript("顾总，你签不签？")
    )[0]
    assert finding.rule_id == "FUND_CAST_DRIFT"
    assert finding.passed is True
    assert finding.needs_human is False
    assert finding.severity == "soft"


def test_title_missing_from_transcript_is_flagged() -> None:
    finding = cast_consistency_findings(
        _segs("沈爷一脚踹开门。"), _transcript("你给我滚出去。")
    )[0]
    assert finding.passed is False
    assert finding.needs_human is True
    assert "沈爷" in finding.message
    assert finding.prompt_quote


def test_same_surname_with_multiple_titles_is_flagged() -> None:
    finding = cast_consistency_findings(
        _segs("顾总冷笑一声。", "顾先生没再说话。"),
        _transcript("顾总来了。顾先生也来了。"),
    )[0]
    assert finding.passed is False
    assert "同一姓氏出现多种称谓写法" in finding.message
    assert "顾→先生/总" in finding.message


def test_review_script_reports_cast_drift_only_with_transcript() -> None:
    script = {
        "hook": "她一进门就把婚书摔在桌上。",
        "segments": [
            {
                "episode": 1,
                "start": 0.0,
                "end": 3.0,
                "text": "沈爷一脚踹开门，屋里没人敢动。",
            }
        ],
        "cta": "",
    }
    with_transcript = A.review_script(script, _transcript("屋里没人敢动。"))
    by_id = {finding.rule_id: finding for finding in with_transcript.findings}
    assert by_id["FUND_CAST_DRIFT"].passed is False
    without_transcript = A.review_script(script, [])
    ids = {finding.rule_id for finding in without_transcript.findings}
    assert "FUND_CAST_DRIFT" not in ids


def test_same_surname_couple_titles_are_not_flagged_as_drift() -> None:
    """同姓夫妻（顾总/顾太太）是两个人：跨性别称谓不算同人换称，免得误导人工复核。"""
    finding = cast_consistency_findings(
        _segs("顾总把协议推过去。", "顾太太气得发抖。"),
        _transcript("顾总，你签不签？顾太太，您别急。"),
    )[0]
    assert finding.passed is True
    assert finding.needs_human is False


def test_same_gender_titles_with_same_surname_still_report_drift() -> None:
    finding = cast_consistency_findings(
        _segs("顾太太冷笑。", "顾夫人起身离开。"),
        _transcript("顾太太来了。顾夫人也来了。"),
    )[0]
    assert finding.passed is False
    assert "同一姓氏出现多种称谓写法" in finding.message
