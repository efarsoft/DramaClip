"""同键并发请求合流（single-flight，2026-12-05 A0-2 削峰）。

为什么存在：纯读查询被「轮询 + 手动刷新 + 首屏并发」同时打时，池里的每个请求
都在完整执行同一份计算，池容量被重复劳动吃光，排队者只能等客户端预算超时。
合流让同一份查询只执行一次，其余等待者共享结果——**这是削峰，不是扩容**。

边界纪律：
- 只允许纯读、同参数可交换的方法进合流（调用方给白名单），写方法绝不进来；
- 领导者执行期间到达的请求共享同一次执行；领导者结束后到达的正常重新执行；
- 领导者抛异常时等待者收到同一异常（``Router.dispatch`` 已把业务异常转成
  错误响应，所以这里实际只会见到编程错误）；
- 每个请求的 ``id`` 不同，合流的是**结果体**，回包时由调用方各自换 id。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future


class SingleFlight[T]:
    """按 key 合流并发执行；线程安全，单实例可被多个 RPC 线程共用。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, Future[T]] = {}
        self._joined = 0

    @property
    def joined_count(self) -> int:
        """被合流（未执行）的跟随者总数，供诊断日志与测试观察。"""
        with self._lock:
            return self._joined

    def run(self, key: str, fn: Callable[[], T]) -> tuple[T, bool]:
        """执行或合流。返回 ``(结果, 是否为领导者)``。

        领导者负责真正执行并唤醒等待者；跟随者只等结果，不重复劳动。
        """
        with self._lock:
            future = self._inflight.get(key)
            if future is not None:
                self._joined += 1
                leader = False
            else:
                future = Future()
                self._inflight[key] = future
                leader = True
        if not leader:
            return future.result(), False
        try:
            value = fn()
        except BaseException as exc:  # noqa: BLE001 - 异常必须原样传给等待者
            with self._lock:
                self._inflight.pop(key, None)
            future.set_exception(exc)
            raise
        # 先摘除再交付：摘除后新到的请求重新执行，不会挂在一个马上要失效的 future 上。
        with self._lock:
            self._inflight.pop(key, None)
        future.set_result(value)
        return value, True
