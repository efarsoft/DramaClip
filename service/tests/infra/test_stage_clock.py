"""StageClock 契约：顺序记账、异常照记、汇总格式。全部用假时钟做确定性断言。"""

from __future__ import annotations

import pytest

from dramaclip.infra.stage_clock import StageClock


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_records_spans_in_order() -> None:
    clock = _Clock()
    stages = StageClock(clock)
    with stages.stage("转写"):
        clock.now += 10.0
    with stages.stage("语义"):
        clock.now += 58.0
    assert stages.summary() == "转写 10s / 语义 58s"


def test_minutes_format_kicks_in_at_a_minute() -> None:
    clock = _Clock()
    stages = StageClock(clock)
    with stages.stage("转写"):
        clock.now += 192.0
    assert stages.summary() == "转写 3.2m"


def test_exception_still_records_elapsed() -> None:
    clock = _Clock()
    stages = StageClock(clock)
    with pytest.raises(RuntimeError), stages.stage("视觉"):
        clock.now += 7.0
        raise RuntimeError("模型炸了")
    assert stages.summary() == "视觉 7s"


def test_empty_clock_summarizes_to_empty_string() -> None:
    assert StageClock(_Clock()).summary() == ""


def test_record_appends_a_known_span_and_clamps_negative() -> None:
    stages = StageClock(_Clock())
    stages.record("ASR转写", 12.5)
    stages.record("异常值", -3.0)
    assert stages.spans == [("ASR转写", 12.5), ("异常值", 0.0)]
    assert stages.summary() == "ASR转写 12s / 异常值 0s"


def test_nested_child_records_are_not_counted_as_top_level_spans() -> None:
    clock = _Clock()
    stages = StageClock(clock)

    with stages.stage("转写/场景/音频"):
        clock.now += 12.0
        stages.record("ASR转写", 9.0)
        stages.record("场景检测", 2.0)
    with stages.stage("语义层"):
        clock.now += 5.0

    assert stages.top_level_spans == [
        ("转写/场景/音频", 12.0),
        ("语义层", 5.0),
    ]
    assert stages.top_level_seconds == 17.0
    # 人读账面仍保留子阶段，但明确挂在父阶段内，避免把父子项再人工求和。
    summary = stages.summary()
    assert summary.startswith("转写/场景/音频 12s（")
    assert "ASR转写 9s" in summary
    assert "场景检测 2s" in summary
    assert summary.endswith(" / 语义层 5s")
