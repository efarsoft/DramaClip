"""RPC 统一分发：IPC 与 Agent 共用池分类、有界配额、single-flight 与超时语义。"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError

from dramaclip.infra.single_flight import SingleFlight
from dramaclip.transport.rpc import (
    INTERNAL_ERROR,
    SERVICE_BUSY,
    Router,
    RpcRequest,
    RpcResponse,
    error_response,
)

logger = logging.getLogger("dramaclip.ipc")


class RpcDispatchBusy(Exception):
    """请求未执行：目标池配额已满，可安全重试。"""


class RpcDispatchTimeout(Exception):
    """请求等待执行超时；底层任务可能仍在运行，配额由任务结束时归还。"""


_MAX_COALESCED_FOLLOWERS = 16
_COALESCE_STALE_S = 60.0


def dedup_key(request: RpcRequest) -> str:
    """同键合流的键：方法 + 规范化参数（id 不算，同一个查询换个 id 还是同一份结果）。"""
    return request.method + "\x00" + json.dumps(
        request.params, sort_keys=True, ensure_ascii=False
    )


class _Flight:
    """一趟在途的只读查询：leader 在工人里跑，重复请求挂在这里等结果。"""

    __slots__ = ("created_at", "followers", "key")

    def __init__(self, key: str) -> None:
        self.key = key
        self.created_at = time.monotonic()
        self.followers: list[tuple[RpcRequest, Callable[[RpcResponse], None]]] = []


class QueryCoalescer:
    """同键只读查询合流：重复请求挂在在途那趟上，**不占工人也不占配额**。

    旧做法（singleflight 在 execute_request 里）让重复请求各自进池、在 worker 上
    阻塞等 leader 的结果：3 个只读工人被 3 个纯粹的等待者占死，project.list 只能
    排队，配额 7 一满就回 -32090（2026-12-05 真机实锤 114s）。合流搬到**提交前**：
    重复请求在读线程上挂个名字立刻返回，leader 结束时统一回包。

    ``max_followers`` 是单趟的挂载上限（响应可能十几 MB，每个追随者都要发一次）；
    超了就走正常提交路径（占配额排队）。``stale_s`` 兜住 leader 悬死（连接断了没
    走到 close）：超时的在途趟不再接客，下一个请求重开一趟。
    """

    def __init__(
        self,
        *,
        max_followers: int = _MAX_COALESCED_FOLLOWERS,
        stale_s: float = _COALESCE_STALE_S,
    ) -> None:
        self._lock = threading.Lock()
        self._flights: dict[str, _Flight] = {}
        self._max_followers = max_followers
        self._stale_s = stale_s
        self._joined = 0

    @property
    def joined_count(self) -> int:
        """累计挂到在途趟上的追随者数（诊断/测试用）。"""
        return self._joined

    @property
    def in_flight_count(self) -> int:
        """当前在途趟数（诊断用）。"""
        with self._lock:
            return len(self._flights)

    def join(
        self, key: str, request: RpcRequest, deliver: Callable[[RpcResponse], None]
    ) -> bool:
        """挂到在途那趟上；没有在途趟/趟太老/挂满了都返回 False，交给正常提交。"""
        with self._lock:
            flight = self._flights.get(key)
            if flight is None:
                return False
            if time.monotonic() - flight.created_at > self._stale_s:
                self._flights.pop(key, None)
                return False
            if len(flight.followers) >= self._max_followers:
                return False
            flight.followers.append((request, deliver))
            self._joined += 1
            return True

    def open(self, key: str) -> _Flight:
        flight = _Flight(key)
        with self._lock:
            self._flights[key] = flight
        return flight

    def close(self, flight: _Flight) -> list[tuple[RpcRequest, Callable[[RpcResponse], None]]]:
        with self._lock:
            if self._flights.get(flight.key) is flight:
                del self._flights[flight.key]
            followers = list(flight.followers)
            flight.followers.clear()
            return followers


def execute_request(
    router: Router,
    request: RpcRequest,
    *,
    light_query: Callable[[str], bool],
    singleflight: SingleFlight[RpcResponse],
    slots: threading.BoundedSemaphore | None = None,
    submitted_at: float | None = None,
) -> RpcResponse:
    """在调用方已取得的池配额内执行一个请求，并在 finally 归还配额。"""
    start = time.monotonic()
    waited = 0.0 if submitted_at is None else start - submitted_at
    try:
        if light_query(request.method):
            response, leader = singleflight.run(
                dedup_key(request), lambda: router.dispatch(request)
            )
            if not leader:
                response = response.model_copy(update={"id": request.id})
        else:
            response = router.dispatch(request)
    finally:
        if slots is not None:
            slots.release()
    elapsed = time.monotonic() - start
    if waited > 0.5:
        logger.warning(
            "RPC 排队 %.1fs: %s（池=%s；排队超 0.5s 即池饥饿信号）",
            waited,
            request.method,
            threading.current_thread().name,
        )
    if elapsed > 5.0:
        logger.warning(
            "慢查询 %.1fs: %s（读连接已分离，此处 >5s 说明查询本身重或 DB 大）",
            elapsed,
            request.method,
        )
    return response


class RpcDispatcher:
    """同一套 RPC 池同时服务桌面 IPC 与 Agent 生产链。"""

    def __init__(
        self,
        router: Router,
        read_router: Router,
        rpc_executor: ThreadPoolExecutor,
        query_executor: ThreadPoolExecutor,
        *,
        light_query: Callable[[str], bool],
        query_slots: threading.BoundedSemaphore,
        rpc_slots: threading.BoundedSemaphore,
        singleflight: SingleFlight[RpcResponse],
        coalescer: QueryCoalescer | None = None,
    ) -> None:
        self._router = router
        self._read_router = read_router
        self._rpc_executor = rpc_executor
        self._query_executor = query_executor
        self._light_query = light_query
        self._query_slots = query_slots
        self._rpc_slots = rpc_slots
        self._singleflight = singleflight
        self._coalescer = QueryCoalescer() if coalescer is None else coalescer

    def _lane(
        self, method: str
    ) -> tuple[Router, ThreadPoolExecutor, threading.BoundedSemaphore, str]:
        if self._light_query(method):
            return self._read_router, self._query_executor, self._query_slots, "查询池"
        return self._router, self._rpc_executor, self._rpc_slots, "执行池"

    def submit(self, request: RpcRequest, deliver: Callable[[RpcResponse], None]) -> None:
        """异步提交给 IPC；配额满立即抛 busy，不进入无界队列。

        只读查询先看有没有在途的同键趟：有就挂上去立刻返回——等待者不占工人、
        不占配额（旧做法把 3 个只读工人全给了等待者，2026-12-05 实锤）。
        """
        router, executor, slots, lane = self._lane(request.method)
        light = self._light_query(request.method)
        key = ""
        if light:
            key = dedup_key(request)
            if self._coalescer.join(key, request, deliver):
                return
        if not slots.acquire(blocking=False):
            raise RpcDispatchBusy(f"服务繁忙（{lane}已满），请求未执行，请稍后重试")
        submitted_at = time.monotonic()
        flight = self._coalescer.open(key) if light else None
        try:
            executor.submit(
                self._submit_and_deliver,
                router,
                request,
                slots,
                submitted_at,
                deliver,
                flight,
            )
        except RuntimeError:
            slots.release()
            if flight is not None:
                self._coalescer.close(flight)  # 没人执行：撤掉登记，不让追随者空等
            raise

    def _submit_and_deliver(
        self,
        router: Router,
        request: RpcRequest,
        slots: threading.BoundedSemaphore,
        submitted_at: float,
        deliver: Callable[[RpcResponse], None],
        flight: _Flight | None = None,
    ) -> None:
        try:
            response = execute_request(
                router,
                request,
                light_query=self._light_query,
                singleflight=self._singleflight,
                slots=slots,
                submitted_at=submitted_at,
            )
        except BaseException:
            # 领导那趟炸了：追随者也要有个回音，不能挂在死趟上等客户端 30s 超时。
            followers = self._coalescer.close(flight) if flight is not None else []
            for follower, follower_deliver in followers:
                follower_deliver(
                    error_response(follower.id, INTERNAL_ERROR, "查询执行失败，请重试")
                )
            raise
        followers = self._coalescer.close(flight) if flight is not None else []
        deliver(response)
        for follower, follower_deliver in followers:
            follower_deliver(response.model_copy(update={"id": follower.id}))

    @property
    def coalesced_count(self) -> int:
        """累计被合流的只读重复请求数：这些请求没占工人也没占配额。"""
        return self._coalescer.joined_count

    def call(self, request: RpcRequest, *, timeout_s: float | None = None) -> RpcResponse:
        """同步提交给 Agent；超时不取消底层任务，也不提前归还其配额。"""
        router, executor, slots, lane = self._lane(request.method)
        if not slots.acquire(blocking=False):
            raise RpcDispatchBusy(f"服务繁忙（{lane}已满），请求未执行，请稍后重试")
        submitted_at = time.monotonic()
        try:
            future = executor.submit(
                execute_request,
                router,
                request,
                light_query=self._light_query,
                singleflight=self._singleflight,
                slots=slots,
                submitted_at=submitted_at,
            )
        except RuntimeError:
            slots.release()
            raise
        try:
            return future.result(timeout=timeout_s)
        except TimeoutError as exc:
            timeout_text = "未知" if timeout_s is None else f"{timeout_s:g}s"
            raise RpcDispatchTimeout(
                f"服务执行超时（{lane}，{timeout_text}）；任务可能仍在运行"
            ) from exc


def busy_response(request: RpcRequest, exc: RpcDispatchBusy) -> dict[str, object]:
    """IPC 忙响应信封；集中定义避免 Agent/桌面两套文案漂移。"""
    return error_response(request.id, SERVICE_BUSY, str(exc)).model_dump(exclude_none=True)
