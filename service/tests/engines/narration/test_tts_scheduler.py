"""槽位并集合成调度：分片、进度单调、槽位隔离、首错与取消语义。"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import pytest

from dramaclip.engines.narration.tts_scheduler import SlotRunner


@dataclass(frozen=True)
class _Item:
    id: str


class _FakePool:
    def __init__(self, slot: int) -> None:
        self.slot = slot
        self.seen: list[str] = []


def _work_factory(delay: float = 0.0, fail_on: str = ""):
    def _work(item: _Item, pool: _FakePool) -> tuple[str, str]:
        if delay:
            time.sleep(delay)
        if fail_on and item.id == fail_on:
            raise ValueError(f"boom {item.id}")
        pool.seen.append(item.id)
        return item.id, f"{pool.slot}:{item.id}"

    return _work


def test_parallel_runs_every_item_and_keeps_slots_isolated() -> None:
    items = [_Item(f"s{index}") for index in range(9)]
    pools: dict[int, _FakePool] = {}
    progress: list[tuple[int, int]] = []
    lock = threading.Lock()

    def _factory(slot: int) -> _FakePool:
        pools.setdefault(slot, _FakePool(slot))
        return pools[slot]

    def _on_progress(done: int, total: int) -> None:
        with lock:
            progress.append((done, total))

    runner = SlotRunner(
        slots=3, pool_factory=_factory, work=_work_factory(0.01), on_progress=_on_progress
    )
    result = runner.run(items)

    assert set(result) == {item.id for item in items}
    # 每个槽位只碰自己的池：结果里的槽位号就是执行它的池
    for item_id, value in result.items():
        slot = int(value.split(":")[0])
        assert item_id in pools[slot].seen
    # 进度单调递增且收口在 (N, N)
    assert [done for done, _total in progress] == list(range(1, len(items) + 1))
    assert progress[-1] == (len(items), len(items))


def test_serial_path_single_slot() -> None:
    items = [_Item("a"), _Item("b")]
    runner = SlotRunner(slots=1, pool_factory=_FakePool, work=_work_factory())
    assert runner.run(items) == {"a": "0:a", "b": "0:b"}


def test_first_error_propagates_and_stops_new_items() -> None:
    items = [_Item(f"s{index}") for index in range(8)]
    runner = SlotRunner(
        slots=2, pool_factory=_FakePool, work=_work_factory(fail_on="s2")
    )
    with pytest.raises(ValueError, match="boom s2"):
        runner.run(items)


def test_cancel_is_reported_as_cancel_message() -> None:
    items = [_Item(f"s{index}") for index in range(6)]
    cancel = threading.Event()
    cancel.set()
    runner = SlotRunner(
        slots=2,
        pool_factory=_FakePool,
        work=_work_factory(),
        cancel=cancel,
        cancel_message="导出已取消：配音在段间中断",
    )
    with pytest.raises(RuntimeError, match="配音在段间中断"):
        runner.run(items)


def test_empty_input_returns_empty() -> None:
    runner = SlotRunner(slots=2, pool_factory=_FakePool, work=_work_factory())
    assert runner.run([]) == {}
