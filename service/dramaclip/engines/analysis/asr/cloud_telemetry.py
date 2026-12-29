"""云端 ASR 单次转写批次的调用级计数（性能埋点，只读旁路）。

云端引擎是跨集共享的单例，分析作业还可能并发，不能把“本片重试了几次”挂在
实例字段上（会串集、串线程）。这里用 ContextVar 圈定一次 ``transcribe`` 调用：
分析管线在调用外层开一个批次作用域，引擎内部各请求点把计数写进当前作用域，
调用返回后由管线取快照并入 ``asr_transcribe`` 指标。

切片并发跑在独立线程池，ContextVar 不会自动传到 worker，提交每个切片任务前
需在提交线程单独 ``copy_context()``；计数对象本身加锁，兼容多片并发上报。

作用域外（本地引擎、未接埋点的调用方）所有 record_* 都是空操作，绝不影响转写。
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Iterator
from contextlib import contextmanager


class CloudAsrCounters:
    """一次云端转写批次的切片/重试/耗时聚合；worker 并发写入需加锁。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.chunks = 0
        self.empty_chunks = 0
        self.net_retries = 0
        self.rate_retries = 0
        self.server_retries = 0
        self.retry_wait_s = 0.0
        self.wall_sum_s = 0.0
        self.wall_max_s = 0.0

    def observe_chunk(self, *, wall_s: float, empty: bool) -> None:
        seconds = max(0.0, float(wall_s))
        with self._lock:
            self.chunks += 1
            if empty:
                self.empty_chunks += 1
            self.wall_sum_s += seconds
            if seconds > self.wall_max_s:
                self.wall_max_s = seconds

    def add_retry(self, reason: str, wait_s: float = 0.0) -> None:
        """记录一次传输重试；业务静音片等特殊分支不计入。"""
        with self._lock:
            if reason == "rate_limited":
                self.rate_retries += 1
            elif reason in {"http_5xx", "timeout", "network"}:
                if reason == "http_5xx":
                    self.server_retries += 1
                else:
                    self.net_retries += 1
            else:
                self.net_retries += 1
            self.retry_wait_s += max(0.0, float(wait_s))

    def add_net_retry(self, count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            self.net_retries += int(count)

    def snapshot(self) -> dict[str, object]:
        """导出可直接并入指标事件的纯标量；键统一 ``cloud_`` 前缀。"""
        with self._lock:
            return {
                "cloud_chunks": self.chunks,
                "cloud_empty_chunks": self.empty_chunks,
                "cloud_net_retries": self.net_retries,
                "cloud_rate_retries": self.rate_retries,
                "cloud_server_retries": self.server_retries,
                "cloud_retry_wait_s": round(self.retry_wait_s, 3),
                "cloud_chunk_wall_s": round(self.wall_sum_s, 3),
                "cloud_chunk_max_s": round(self.wall_max_s, 3),
            }


_CURRENT: contextvars.ContextVar[CloudAsrCounters | None] = contextvars.ContextVar(
    "dramaclip_cloud_asr_counters", default=None
)


@contextmanager
def cloud_asr_batch() -> Iterator[CloudAsrCounters]:
    """圈定一次转写的云端计数作用域，退出后还原外层作用域（可嵌套/复用）。"""
    counters = CloudAsrCounters()
    token = _CURRENT.set(counters)
    try:
        yield counters
    finally:
        _CURRENT.reset(token)


def record_chunk(*, wall_s: float, empty: bool) -> None:
    """记录一个切片请求的墙钟与是否无有效句子；无批次作用域时为空操作。"""
    counters = _CURRENT.get()
    if counters is not None:
        counters.observe_chunk(wall_s=wall_s, empty=empty)


def record_net_retry() -> None:
    """记录一次网络类失败后的退避重试；无批次作用域时为空操作。"""
    counters = _CURRENT.get()
    if counters is not None:
        counters.add_net_retry(1)


def record_retry(reason: str, wait_s: float) -> None:
    """记录治理器裁决后的一次重试等待；无批次作用域时为空操作。"""
    counters = _CURRENT.get()
    if counters is not None:
        counters.add_retry(reason, wait_s)
