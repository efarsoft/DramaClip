"""B4 结构连续性软诊断：original_run / cross_episode_bridge / cold_open。

三条都是 soft + 需人工复核，不拦截——本测试钉死诊断的触发与不触发边界。
"""

from __future__ import annotations

from dramaclip.engines.narration.structure_continuity import (
    structure_continuity_findings,
)


def _seg(episode: str, audio: str) -> dict[str, str]:
    return {"episode_id": episode, "audio": audio}


def _by_rule(findings: list) -> dict[str, bool]:
    return {finding.rule_id: finding.passed for finding in findings}


def test_clean_timeline_passes_all() -> None:
    """旁白钩子开场、原声/旁白交替、无跨集长原声：三条全通过。"""
    timeline = [
        _seg("1", "narration"),
        _seg("1", "original"),
        _seg("1", "narration"),
        _seg("2", "narration"),
        _seg("2", "original"),
    ]

    result = _by_rule(structure_continuity_findings(timeline))

    assert result["STRUCT_ORIGINAL_RUN"] is True
    assert result["STRUCT_CROSS_EPISODE_BRIDGE"] is True
    assert result["STRUCT_COLD_OPEN"] is True


def test_original_run_flags_three_consecutive_original() -> None:
    """连续 3 段原声无旁白 → 触发 original_run（soft，需人工）。"""
    timeline = [
        _seg("1", "narration"),
        _seg("1", "original"),
        _seg("1", "original"),
        _seg("1", "original"),
    ]

    findings = structure_continuity_findings(timeline)
    run = next(f for f in findings if f.rule_id == "STRUCT_ORIGINAL_RUN")

    assert run.passed is False
    assert run.severity == "soft"
    assert run.needs_human is True
    assert "连续原声" in run.message


def test_two_consecutive_original_does_not_trip() -> None:
    """连续 2 段原声未达阈值，不触发——边界不多报。"""
    timeline = [_seg("1", "narration"), _seg("1", "original"), _seg("1", "original")]

    run = next(
        f
        for f in structure_continuity_findings(timeline)
        if f.rule_id == "STRUCT_ORIGINAL_RUN"
    )

    assert run.passed is True


def test_cross_episode_bridge_flags_original_across_switch() -> None:
    """跨集切换点前后都是原声 → 触发桥接诊断。"""
    timeline = [
        _seg("1", "narration"),
        _seg("1", "original"),
        _seg("2", "original"),
        _seg("2", "narration"),
    ]

    findings = structure_continuity_findings(timeline)
    bridge = next(f for f in findings if f.rule_id == "STRUCT_CROSS_EPISODE_BRIDGE")

    assert bridge.passed is False
    assert bridge.needs_human is True
    assert "跨集切换前后都是原声" in bridge.message


def test_cross_episode_narration_bridge_passes() -> None:
    """跨集切换点有一段是旁白，就不算「前后都原声」，不触发。"""
    timeline = [_seg("1", "original"), _seg("2", "narration")]

    bridge = next(
        f
        for f in structure_continuity_findings(timeline)
        if f.rule_id == "STRUCT_CROSS_EPISODE_BRIDGE"
    )

    assert bridge.passed is True


def test_cold_open_flags_non_narration_first_segment() -> None:
    """第一段是原声（冷开场）→ 触发 cold_open；首段旁白则不触发。"""
    cold = structure_continuity_findings([_seg("1", "original"), _seg("1", "narration")])
    cold_open = next(f for f in cold if f.rule_id == "STRUCT_COLD_OPEN")

    warm = structure_continuity_findings([_seg("1", "narration"), _seg("1", "original")])
    warm_open = next(f for f in warm if f.rule_id == "STRUCT_COLD_OPEN")

    assert cold_open.passed is False
    assert cold_open.needs_human is True
    assert warm_open.passed is True


def test_empty_timeline_does_not_flag_cold_open() -> None:
    """空时间轴：没有第一段，不报冷开场。"""
    cold_open = next(
        f
        for f in structure_continuity_findings([])
        if f.rule_id == "STRUCT_COLD_OPEN"
    )

    assert cold_open.passed is True
