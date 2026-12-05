"""只读查询合流：重复请求挂在在途那趟上，不占工人也不占配额。

真机立案（2026-12-05）：singleflight 原先在 execute_request 里阻塞等 leader，
3 个只读工人全被等待者占死，project.list 排在后面吃 -32090。合流搬到提交前：
追随者在读线程上挂个名字就返回，leader 结束时统一回包。
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from dramaclip.infra.single_flight import SingleFlight
from dramaclip.transport.dispatcher import QueryCoalescer, RpcDispatcher
from dramaclip.transport.rpc import Router, RpcRequest

_LIGHT = lambda _method: True  # noqa: E731 - 测试里就是常量谓词


def _dispatcher(
    router: Router,
    *,
    slots: threading.BoundedSemaphore,
    query_workers: int = 1,
    coalescer: QueryCoalescer | None = None,
) -> tuple[RpcDispatcher, ThreadPoolExecutor, ThreadPoolExecutor]:
    query_executor = ThreadPoolExecutor(max_workers=query_workers, thread_name_prefix="q")
    rpc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="r")
    dispatcher = RpcDispatcher(
        router,
        router,
        rpc_executor,
        query_executor,
        light_query=_LIGHT,
        query_slots=slots,
        rpc_slots=threading.BoundedSemaphore(4),
        singleflight=SingleFlight(),
        coalescer=coalescer,
    )
    return dispatcher, query_executor, rpc_executor


def _wait_until(predicate, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_followers_take_neither_worker_nor_slot() -> None:
    """1 个工人 + 1 个配额：3 个重复请求照样都要有回音，且底层只执行一次。"""
    gate = threading.Event()
    calls: list[int] = []
    router = Router()

    def handler(_params: dict[str, object]) -> dict[str, object]:
        calls.append(1)
        gate.wait(5.0)
        return {"ok": True}

    router.register("project.list", handler)
    slots = threading.BoundedSemaphore(1)
    dispatcher, query_executor, rpc_executor = _dispatcher(router, slots=slots)
    delivered: list[object] = []
    try:
        dispatcher.submit(RpcRequest(id="0", method="project.list", params={}), delivered.append)
        assert _wait_until(lambda: calls), "leader 没进工人"
        for index in range(1, 4):
            # 配额已被 leader 占满：追随者不许因此抛 busy，也不许再占工人
            dispatcher.submit(
                RpcRequest(id=str(index), method="project.list", params={}), delivered.append
            )
        gate.set()
        assert _wait_until(lambda: len(delivered) == 4), f"追随者没被回包：{delivered}"
    finally:
        gate.set()
        query_executor.shutdown(wait=True)
        rpc_executor.shutdown(wait=True)

    assert calls == [1], "重复请求不该各自执行一次"
    assert [item.id for item in delivered] == ["0", "1", "2", "3"]  # type: ignore[attr-defined]
    assert slots.acquire(blocking=False), "配额没归还"
    slots.release()


def test_leader_failure_gives_followers_an_answer() -> None:
    """领导那趟炸了，追随者立刻收到错误回音，不挂在死趟上等 30s。"""
    gate = threading.Event()
    router = Router()

    def handler(_params: dict[str, object]) -> dict[str, object]:
        gate.wait(5.0)
        raise RuntimeError("炸了")

    router.register("project.list", handler)
    dispatcher, query_executor, rpc_executor = _dispatcher(
        router, slots=threading.BoundedSemaphore(2)
    )
    delivered: list[object] = []
    try:
        dispatcher.submit(RpcRequest(id="a", method="project.list", params={}), delivered.append)
        assert _wait_until(lambda: True)
        time.sleep(0.05)
        dispatcher.submit(RpcRequest(id="b", method="project.list", params={}), delivered.append)
        gate.set()
        # Router.dispatch 自己把异常兜成 error 响应：leader 和追随者各收到一份
        assert _wait_until(lambda: len(delivered) == 2), f"追随者没回音：{delivered}"
    finally:
        gate.set()
        query_executor.shutdown(wait=True)
        rpc_executor.shutdown(wait=True)
    by_id = {item.id: item for item in delivered}  # type: ignore[attr-defined]
    assert set(by_id) == {"a", "b"}
    assert by_id["b"].error is not None, "追随者必须拿到回音，不能空等"


def test_stale_flight_stops_taking_followers() -> None:
    """leader 悬死（连接断了没走到 close）：超时的在途趟不再接客。"""
    coalescer = QueryCoalescer(stale_s=0.01)
    coalescer.open("k")
    time.sleep(0.05)
    assert not coalescer.join("k", RpcRequest(id="x", method="m", params={}), lambda _r: None)


def test_follower_cap_falls_back_to_normal_submit() -> None:
    coalescer = QueryCoalescer(max_followers=2)
    coalescer.open("k")
    deliver = lambda _response: None  # noqa: E731
    assert coalescer.join("k", RpcRequest(id="1", method="m", params={}), deliver)
    assert coalescer.join("k", RpcRequest(id="2", method="m", params={}), deliver)
    assert not coalescer.join("k", RpcRequest(id="3", method="m", params={}), deliver)


@pytest.mark.parametrize("params", [{}, {"a": 1}])
def test_dedup_key_ignores_request_id(params: dict[str, object]) -> None:
    from dramaclip.transport.dispatcher import dedup_key

    first = RpcRequest(id="1", method="project.list", params=params)
    second = RpcRequest(id="2", method="project.list", params=params)
    assert dedup_key(first) == dedup_key(second)
