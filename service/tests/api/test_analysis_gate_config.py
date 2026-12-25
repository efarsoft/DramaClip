"""hardware.analysis_parallel 启动配置分析并发闸（flows.analysis._AnalysisGate）。

闸是进程级单例：用例结束必须恢复自动容量，避免污染同进程后续 drain 断言
（test_analysis_resilience 直接把信号量抽干并与 ANALYSIS_CAPACITY 比对）。
"""

from __future__ import annotations

import pytest

from dramaclip.flows import analysis as flows_analysis
from dramaclip.infra import compute_budget


@pytest.fixture
def _restore_auto_gate():
    yield
    flows_analysis.configure_analysis_gate("0")


def test_configure_manual_capacity_replaces_gate(_restore_auto_gate) -> None:
    capacity = flows_analysis.configure_analysis_gate("3")
    assert capacity == 3
    assert flows_analysis.ANALYSIS_CAPACITY == 3
    assert flows_analysis._analysis_gate.capacity == 3

    drained = 0
    while flows_analysis._analysis_semaphore.acquire(blocking=False):
        drained += 1
    assert drained == 3
    for _ in range(drained):
        flows_analysis._analysis_semaphore.release()


def test_configure_auto_uses_budget_formula(monkeypatch, _restore_auto_gate) -> None:
    monkeypatch.setattr(compute_budget, "cpu_count", lambda: 16)
    assert flows_analysis.configure_analysis_gate("0") == 2
    assert flows_analysis._analysis_gate.capacity == 2
