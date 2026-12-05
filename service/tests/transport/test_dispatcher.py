"""统一 RPC dispatcher：池分类、有界配额、超时与读写隔离。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from dramaclip.infra.single_flight import SingleFlight
from dramaclip.transport.dispatcher import RpcDispatchBusy, RpcDispatcher, RpcDispatchTimeout
from dramaclip.transport.rpc import Router, RpcRequest, RpcResponse


def _dispatcher(
    write_router: Router,
    read_router: Router,
    rpc_executor: ThreadPoolExecutor,
    query_executor: ThreadPoolExecutor,
    *,
    rpc_capacity: int = 4,
    query_capacity: int = 4,
) -> RpcDispatcher:
    return RpcDispatcher(
        write_router,
        read_router,
        rpc_executor,
        query_executor,
        light_query=lambda method: method == "test.read",
        query_slots=threading.BoundedSemaphore(query_capacity),
        rpc_slots=threading.BoundedSemaphore(rpc_capacity),
        singleflight=SingleFlight[RpcResponse](),
    )


def test_read_and_write_methods_use_their_own_routers() -> None:
    write_router = Router()
    read_router = Router()
    write_router.register("test.write", lambda _params: {"lane": "write"})
    read_router.register("test.read", lambda _params: {"lane": "read"})
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        dispatcher = _dispatcher(write_router, read_router, rpc_executor, query_executor)
        write = dispatcher.call(RpcRequest(id="w", method="test.write", params={}))
        read = dispatcher.call(RpcRequest(id="r", method="test.read", params={}))
    assert write.result == {"lane": "write"}
    assert read.result == {"lane": "read"}


def test_full_lane_returns_busy_without_running_handler() -> None:
    router = Router()
    calls: list[int] = []
    router.register("test.write", lambda _params: calls.append(1) or {"ok": True})
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        dispatcher = _dispatcher(
            router, router, rpc_executor, query_executor, rpc_capacity=0
        )
        with pytest.raises(RpcDispatchBusy, match="未执行"):
            dispatcher.call(RpcRequest(id="w", method="test.write", params={}))
    assert calls == []


def test_timeout_keeps_slot_until_running_task_finishes() -> None:
    router = Router()
    entered = threading.Event()
    release = threading.Event()

    def slow(_params: dict[str, object]) -> dict[str, object]:
        entered.set()
        release.wait(2.0)
        return {"ok": True}

    router.register("test.write", slow)
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        dispatcher = _dispatcher(
            router, router, rpc_executor, query_executor, rpc_capacity=1
        )
        try:
            with pytest.raises(RpcDispatchTimeout, match="任务可能仍在运行"):
                dispatcher.call(
                    RpcRequest(id="w", method="test.write", params={}), timeout_s=0.05
                )
            assert entered.wait(1)
            assert not dispatcher._rpc_slots.acquire(blocking=False)  # noqa: SLF001
        finally:
            release.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if dispatcher._rpc_slots.acquire(blocking=False):  # noqa: SLF001
                dispatcher._rpc_slots.release()  # noqa: SLF001
                break
            time.sleep(0.01)
        else:
            pytest.fail("任务结束后配额未归还")


def test_read_lane_is_not_starved_by_blocked_write() -> None:
    write_router = Router()
    read_router = Router()
    entered = threading.Event()
    release = threading.Event()

    def blocked_write(_params: dict[str, object]) -> dict[str, object]:
        entered.set()
        release.wait(2.0)
        return {"ok": True}

    write_router.register("test.write", blocked_write)
    read_router.register("test.read", lambda _params: {"ok": True, "lane": "read"})
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        dispatcher = _dispatcher(write_router, read_router, rpc_executor, query_executor)
        result: list[RpcResponse] = []

        def run_write() -> None:
            result.append(
                dispatcher.call(RpcRequest(id="w", method="test.write", params={}))
            )

        thread = threading.Thread(target=run_write)
        thread.start()
        try:
            assert entered.wait(1)
            read = dispatcher.call(
                RpcRequest(id="r", method="test.read", params={}), timeout_s=0.5
            )
            assert read.result == {"ok": True, "lane": "read"}
        finally:
            release.set()
            thread.join(timeout=2)
    assert result[0].result == {"ok": True}
