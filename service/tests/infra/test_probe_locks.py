"""A0-3 拆锁：force 探测不占全局锁；探测失败保留旧缓存；gpu 快照不制造空洞。

事故形状：``machine.specs(force=True)`` 在 ``_LOCK`` 内跑 Windows API + 磁盘用量，
慢盘上会把全进程所有 ``specs`` 调用一起卡住；``gpu.snapshot(force=True)`` 先清
缓存，若探测线程随后失败，缓存永久留空、health 永远待定。
"""

from __future__ import annotations

import threading
import time

import dramaclip.infra.gpu as gpu
import dramaclip.infra.machine as machine


def test_specs_force_probe_does_not_block_readers(monkeypatch) -> None:
    """force 探测在锁外跑：持有旧缓存时，非 force 读应立即返回，不等探测。"""
    monkeypatch.setattr(machine, "_CACHE", {"ram_total_gb": 8.0})
    entered = threading.Event()
    gate = threading.Event()

    def slow_probe() -> dict[str, float]:
        entered.set()
        gate.wait(2.0)
        return {"ram_total_gb": 16.0}

    monkeypatch.setattr(machine, "_query_once", slow_probe)

    worker = threading.Thread(target=lambda: machine.specs(force=True))
    worker.start()
    try:
        assert entered.wait(2.0), "force 探测没启动"
        started = time.monotonic()
        got = machine.specs()
        elapsed = time.monotonic() - started
        assert elapsed < 0.5, "非 force 读被 force 探测堵住，说明探测仍在锁内"
        assert got == {"ram_total_gb": 8.0}, "旧读应返回旧缓存，而不是等新值"
    finally:
        gate.set()
        worker.join(5.0)


def test_specs_failure_keeps_previous_cache(monkeypatch) -> None:
    """探测失败不把已知事实砸成未知（旧实现会置空）。"""
    monkeypatch.setattr(machine, "_CACHE", {"ram_total_gb": 8.0})

    def boom() -> dict[str, float]:
        raise OSError("数据盘暂时不可读")

    monkeypatch.setattr(machine, "_query_once", boom)
    assert machine.specs(force=True) == {"ram_total_gb": 8.0}


def test_specs_failure_without_cache_returns_empty(monkeypatch) -> None:
    monkeypatch.setattr(machine, "_CACHE", None)

    def boom() -> dict[str, float]:
        raise OSError("无缓存可退")

    monkeypatch.setattr(machine, "_query_once", boom)
    assert machine.specs(force=True) == {}


def test_gpu_snapshot_force_keeps_cache(monkeypatch) -> None:
    """force 只触发后台刷新，不清缓存——旧实现会立刻返回待定态。"""
    monkeypatch.setattr(gpu, "_CACHE", {"ready": True, "name": "RTX 4060"})
    triggered: list[int] = []
    monkeypatch.setattr(gpu, "prefetch", lambda: triggered.append(1))

    assert gpu.snapshot(force=True) == {"ready": True, "name": "RTX 4060"}
    assert triggered == [1], "force 应触发一次后台刷新"


def test_gpu_snapshot_without_cache_triggers_prefetch(monkeypatch) -> None:
    monkeypatch.setattr(gpu, "_CACHE", None)
    triggered: list[int] = []
    monkeypatch.setattr(gpu, "prefetch", lambda: triggered.append(1))

    assert gpu.snapshot() == dict(gpu._PENDING_FIELDS)  # noqa: SLF001
    assert triggered == [1]


def test_gpu_snapshot_non_force_hits_cache_without_prefetch(monkeypatch) -> None:
    monkeypatch.setattr(gpu, "_CACHE", {"ready": True, "name": "X"})
    triggered: list[int] = []
    monkeypatch.setattr(gpu, "prefetch", lambda: triggered.append(1))

    assert gpu.snapshot() == {"ready": True, "name": "X"}
    assert triggered == [], "有缓存且非 force 时不应触发探测"
