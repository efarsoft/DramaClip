"""旁白并集合成调度：按槽位静态分片、进度单调、首错收敛。

为什么是「槽位」而不是普通线程池：IndexTTS2 这类本地克隆引擎的并发单位是
**进程**（worker 是一问一答的行协议，跨线程复用同一个 worker 就是应答错配），
一个槽位 = 一个独立引擎池 = 一个常驻 worker 进程。所以本模块按槽位静态切片：
第 i 个槽位永远只由第 i 个线程驱动、只碰第 i 个引擎实例。代价是尾部不均（最慢
槽位决定总时长），收益是零共享状态——串行链上最容易出错的「谁在什么时候用了
哪个引擎」被结构性地消除了。

三条纪律与串行路径完全一致：
- 进度单调：完成一段回调一次 `on_progress(done, total)`，`done` 在锁内自增；
- 取消即停：每段开头查 `cancel`，命中就整体按取消语义上抛，不再开新段；
- 首错收敛：任何一段抛错即置停止位（其它槽位把手头这段跑完就退出），
  错误带着段 id 原样上抛——不重试、不静默跳过（配音失败 = 方案失败）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _Failure:
    item_id: str
    error: BaseException


class _Cancelled(Exception):
    """内部信号：取消不是错误，等价于串行路径的「段间中断」。"""


def _chunks[T](items: Sequence[T], slots: int) -> list[list[T]]:
    """静态轮转分片：大段和小段交替落到不同槽位，负担比连续切片均匀。"""
    return [list(items[index::slots]) for index in range(slots)]


class SlotRunner[T]:
    """按槽位并行执行 `work`；`slots<=1` 时退化为同线程串行。"""

    def __init__(
        self,
        *,
        slots: int,
        pool_factory: Callable[[int], Any],
        work: Callable[[T, Any], tuple[str, Any]],
        on_progress: Callable[[int, int], None] | None = None,
        cancel: threading.Event | None = None,
        cancel_message: str = "导出已取消",
    ) -> None:
        self._slots = max(1, int(slots))
        self._pool_factory = pool_factory
        self._work = work
        self._on_progress = on_progress
        self._cancel = cancel
        self._cancel_message = cancel_message
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._done = 0
        self._total = 0
        self._results: dict[str, Any] = {}
        self._failure: _Failure | None = None
        self._cancelled = False

    # ---- 对外 -------------------------------------------------------------
    def run(self, items: Sequence[T]) -> dict[str, Any]:
        """返回 {段 id: 结果}；顺序与输入无关，调用方按自己的顺序取用。"""
        self._total = len(items)
        if not items:
            return {}
        if self._slots == 1:
            self._run_serial(items)
        else:
            self._run_parallel(items)
        if self._cancelled:
            raise RuntimeError(self._cancel_message)
        if self._failure is not None:
            raise self._failure.error
        return self._results

    # ---- 内部 -------------------------------------------------------------
    def _begin_item(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            self._cancelled = True
            raise _Cancelled

    def _finish_item(self, item_id: str, value: Any) -> None:
        with self._lock:
            self._results[item_id] = value
            self._done += 1
            done = self._done
        if self._on_progress is not None:
            self._on_progress(done, self._total)

    def _record(self, item_id: str, exc: BaseException) -> None:
        with self._lock:
            if self._failure is None:
                self._failure = _Failure(item_id, exc)
        self._stop.set()

    def _run_one(self, item: T, pool: Any, slot: int) -> bool:
        """跑一段；返回 False 表示「别再往下跑」（已置停止位）。"""
        if self._stop.is_set():
            return False
        self._begin_item()
        item_id = str(getattr(item, "id", f"slot{slot}"))
        try:
            result_id, value = self._work(item, pool)
        except _Cancelled:
            raise
        except BaseException as exc:  # noqa: BLE001 - 首错原样上抛，带段 id
            self._record(item_id, exc)
            return False
        self._finish_item(result_id, value)
        return True

    def _run_serial(self, items: Sequence[T]) -> None:
        pool = self._pool_factory(0)
        try:
            for item in items:
                if not self._run_one(item, pool, 0):
                    break
        except _Cancelled:
            self._cancelled = True

    def _run_parallel(self, items: Sequence[T]) -> None:
        def _worker(slot: int, chunk: list[T]) -> None:
            pool = self._pool_factory(slot)
            for item in chunk:
                try:
                    if not self._run_one(item, pool, slot):
                        return
                except _Cancelled:
                    return

        chunks = _chunks(items, self._slots)
        with ThreadPoolExecutor(
            max_workers=self._slots, thread_name_prefix="tts-slot"
        ) as executor:
            futures = [
                executor.submit(_worker, slot, chunk)
                for slot, chunk in enumerate(chunks)
                if chunk
            ]
            for future in futures:
                # 槽位线程自己吞了异常（`_run_one` 已记账），这里只兜调度本身的崩
                exc = future.exception()
                if exc is not None:
                    self._record("dispatch", exc)
