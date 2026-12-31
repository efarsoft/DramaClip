"""引号台词接地检查单测：引号里直给的台词必须是转写原句。"""

from __future__ import annotations

from dramaclip.engines.narration import audit
from dramaclip.engines.narration.quote_grounding import quote_grounding_findings

_TRANSCRIPT = [
    {
        "episode": 1,
        "start": 0.0,
        "end": 3.0,
        "speaker": "[角色A]",
        "text": "[角色A]：苏明月，你这般贱婢也配进我苏府大门？",
    },
    {
        "episode": 1,
        "start": 3.0,
        "end": 6.0,
        "speaker": "[角色B]",
        "text": "[角色B]：姐姐莫怕，这婚书是我替你藏下的。",
    },
]


def _segs(text: str) -> list[dict]:
    return [{"episode": 1, "start": 0.0, "end": 3.0, "text": text}]


def test_verbatim_quote_ignores_punctuation_difference() -> None:
    segs = _segs("她只回了一句：“苏明月，你这般贱婢也配进我苏府大门”。")
    finding = quote_grounding_findings(segs, _TRANSCRIPT)[0]
    assert finding.rule_id == "FUND_QUOTE_GROUNDED"
    assert finding.passed is True
    assert finding.needs_human is False


def test_fabricated_quote_flags_soft_and_points_location() -> None:
    segs = _segs("有人冷笑：“你这辈子都别想翻身”。")
    finding = quote_grounding_findings(segs, _TRANSCRIPT)[0]
    assert finding.passed is False
    assert finding.severity == "soft"
    assert finding.needs_human is True
    assert finding.location == "segment[0]"
    assert "你这辈子都别想翻身" in finding.message
    assert "原台词逐字" in finding.prompt_quote
    assert finding.fix_hint


def test_ellipsis_quote_checks_every_fragment() -> None:
    grounded = _segs("她咬牙道：“姐姐莫怕……这婚书是我替你藏下的”。")
    assert quote_grounding_findings(grounded, _TRANSCRIPT)[0].passed is True
    changed = _segs("她咬牙道：“姐姐莫怕……我早把婚书烧了”。")
    finding = quote_grounding_findings(changed, _TRANSCRIPT)[0]
    assert finding.passed is False
    assert "我早把婚书烧了" in finding.message


def test_nested_quote_checks_inner_line() -> None:
    segs = _segs("她低声说：“他走时说‘姐姐莫怕，这婚书是我替你藏下的’”。")
    finding = quote_grounding_findings(segs, _TRANSCRIPT)[0]
    assert finding.passed is True


def test_short_emphasis_quote_is_ignored() -> None:
    segs = _segs("她一句“贱婢”把人气笑了。")
    finding = quote_grounding_findings(segs, _TRANSCRIPT)[0]
    assert finding.passed is True


def test_hook_and_cta_quotes_are_checked() -> None:
    hook = "她只留下一句：“我早就不欠你们顾家”。"
    cta = "那句“婚书是我替你藏下的”还在耳边。"
    finding = quote_grounding_findings(_segs("屋里静得没人敢动。"), _TRANSCRIPT, hook, cta)[0]
    assert finding.passed is False
    assert finding.location == "hook"


def test_same_quote_is_reported_once_at_first_location() -> None:
    segs = [
        {"episode": 1, "start": 0.0, "end": 3.0, "text": "她说：“瞎编的台词”。"},
        {"episode": 1, "start": 3.0, "end": 6.0, "text": "又是那句“瞎编的台词”。"},
    ]
    finding = quote_grounding_findings(segs, _TRANSCRIPT)[0]
    assert finding.location == "segment[0]"
    assert finding.message.count("瞎编的台词") == 1


def test_without_transcript_check_is_skipped() -> None:
    segs = _segs("她说：“瞎编的台词”。")
    assert quote_grounding_findings(segs, [])[0].passed is True
    assert quote_grounding_findings(segs, None)[0].passed is True


def test_review_script_wires_quote_grounding_soft() -> None:
    script = {
        "hook": "全城最怂的账房先生，竟藏着惊天秘密。",
        "segments": [
            {"episode": 1, "start": 0.0, "end": 3.0, "text": "她冷笑：“你这辈子都别想翻身”。"},
            {"episode": 1, "start": 3.0, "end": 6.0, "text": "满屋的人都没敢出声。"},
        ],
        "cta": "",
    }
    report = audit.review_script(script, _TRANSCRIPT)
    finding = next(f for f in report.findings if f.rule_id == "FUND_QUOTE_GROUNDED")
    assert finding.passed is False
    assert finding.severity == "soft"
