"""A0-2 削峰：同一只读查询被并发打进来时只执行一次，但每个请求拿到自己的 id。

场景原型：「重新检测」手动刷新与 5s 轮询同时打 ``system.health`` / ``models.*``，
两个 worker 的查询池被同一份计算重复占用，排队者等到客户端预算超时。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from dramaclip.service_app import ServiceApp
from dramaclip.transport.rpc import Router


def _make_app() -> tuple[ServiceApp, list[dict]]:
    app = ServiceApp("127.0.0.1:0", "t")
    delivered: list[dict] = []
    app._connection = SimpleNamespace(send=lambda payload: delivered.append(payload))  # noqa: SLF001
    return app, delivered


def test_same_query_concurrent_executes_once_with_per_request_ids() -> None:
    app, delivered = _make_app()
    router = Router()
    # 预装契约模型会拦自定义返回形状；测试只关心分发层，先摘掉。
    router._request_models.pop("bgm.library", None)  # noqa: SLF001
    router._result_models.pop("bgm.library", None)  # noqa: SLF001

    gate = threading.Event()
    entered = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def slow_library(_params: dict) -> dict:
        nonlocal calls
        with calls_lock:
            calls += 1
        entered.set()
        gate.wait(2.0)
        return {"items": [{"id": "b1"}]}

    router.register("bgm.library", slow_library)

    rpc_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc-query")
    try:
        first = {"id": "c1", "method": "bgm.library", "params": {"kind": "x"}}
        second = {"id": "c2", "method": "bgm.library", "params": {"kind": "x"}}
        app._on_message(first, router, router, rpc_executor, query_executor)  # noqa: SLF001
        assert entered.wait(2.0), "第一个请求没进 handler"
        app._on_message(second, router, router, rpc_executor, query_executor)  # noqa: SLF001
        # 等第二个请求登记为跟随者（否则它可能晚到、重新执行）。
        # 合流已挪到提交前（RpcDispatcher.submit）：追随者不进池，只在合流器登记。
        for _ in range(200):
            if app._dispatcher is not None and app._dispatcher.coalesced_count >= 1:  # noqa: SLF001
                break
            threading.Event().wait(0.01)
        gate.set()

        for _ in range(200):
            if len(delivered) >= 2:
                break
            threading.Event().wait(0.01)

        assert calls == 1, "同键并发必须只执行一次"
        assert len(delivered) == 2
        assert {item["id"] for item in delivered} == {"c1", "c2"}, "跟随者必须拿回自己的 id"
        assert delivered[0]["result"] == delivered[1]["result"]
        assert app._dispatcher is not None  # noqa: SLF001
        assert app._dispatcher.coalesced_count == 1  # noqa: SLF001
        assert app._singleflight.joined_count == 0  # noqa: SLF001 - 等待者已不进池
    finally:
        gate.set()
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)


def test_different_params_do_not_merge() -> None:
    """参数不同即不同查询，不能合流成错误结果。"""
    app, delivered = _make_app()
    router = Router()
    router._request_models.pop("bgm.library", None)  # noqa: SLF001
    router._result_models.pop("bgm.library", None)  # noqa: SLF001
    router.register("bgm.library", lambda params: {"echo": params["kind"]})

    rpc_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc-query")
    try:
        app._on_message(  # noqa: SLF001
            {"id": "c1", "method": "bgm.library", "params": {"kind": "a"}},
            router, router, rpc_executor, query_executor,
        )
        app._on_message(  # noqa: SLF001
            {"id": "c2", "method": "bgm.library", "params": {"kind": "b"}},
            router, router, rpc_executor, query_executor,
        )
        for _ in range(200):
            if len(delivered) >= 2:
                break
            threading.Event().wait(0.01)
        by_id = {item["id"]: item["result"] for item in delivered}
        assert by_id == {"c1": {"echo": "a"}, "c2": {"echo": "b"}}
        assert app._singleflight.joined_count == 0  # noqa: SLF001
    finally:
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)


def test_write_methods_never_merge() -> None:
    """写方法走 RPC 工作池且绝不进合流——重复执行写请求是数据事故。"""
    app, delivered = _make_app()
    router = Router()
    router._request_models.pop("project.create", None)  # noqa: SLF001
    router._result_models.pop("project.create", None)  # noqa: SLF001
    calls = {"n": 0}

    def create(_params: dict) -> dict:
        calls["n"] += 1
        return {"id": calls["n"]}

    router.register("project.create", create)

    rpc_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc-query")
    try:
        for index in range(3):
            app._on_message(  # noqa: SLF001
                {"id": f"c{index}", "method": "project.create", "params": {"name": "x"}},
                router, router, rpc_executor, query_executor,
            )
        for _ in range(200):
            if len(delivered) >= 3:
                break
            threading.Event().wait(0.01)
        assert calls["n"] == 3, "写方法必须逐条执行，不能合流"
        assert app._singleflight.joined_count == 0  # noqa: SLF001
    finally:
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)
