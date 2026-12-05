"""A0-5 背压：执行池配额满时立刻回 busy（请求未执行），且配额不泄漏。

事故形状：ThreadPoolExecutor 队列无界，池满时请求静默排队，靠客户端 30s 预算
「自杀」，用户看到「到处 RPC 错误」。有界配额把等待换成明确可重试的 busy。
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from dramaclip.service_app import QUERY_CAPACITY, ServiceApp
from dramaclip.transport.rpc import SERVICE_BUSY, Router


def _make_app() -> tuple[ServiceApp, list[dict]]:
    app = ServiceApp("127.0.0.1:0", "t")
    delivered: list[dict] = []
    app._connection = SimpleNamespace(send=lambda payload: delivered.append(payload))  # noqa: SLF001
    return app, delivered


def _router() -> Router:
    router = Router()
    router._request_models.pop("bgm.library", None)  # noqa: SLF001
    router._result_models.pop("bgm.library", None)  # noqa: SLF001
    return router


def test_exhausted_quota_returns_busy_without_running_handler() -> None:
    app, delivered = _make_app()
    router = _router()
    calls: list[int] = []
    router.register("bgm.library", lambda _params: calls.append(1) or {"items": []})

    # 把只读配额全部占住，模拟池内 3 个工人都忙、队列也排满。
    for _ in range(QUERY_CAPACITY):
        app._query_slots.acquire()  # noqa: SLF001

    rpc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc-query")
    try:
        app._on_message(  # noqa: SLF001
            {"id": "c1", "method": "bgm.library", "params": {}},
            router, router, rpc_executor, query_executor,
        )
        assert len(delivered) == 1, "配额满必须立刻回包，不能无声排队"
        assert delivered[0]["error"]["code"] == SERVICE_BUSY
        assert "未执行" in delivered[0]["error"]["message"], "要让客户端知道重试是安全的"
        assert calls == [], "busy 请求不得执行 handler"
    finally:
        for _ in range(QUERY_CAPACITY):
            app._query_slots.release()  # noqa: SLF001
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)


def test_quota_is_released_after_each_request() -> None:
    """连续请求超过配额也不应 busy：配额在 finally 里归还，不泄漏。"""
    app, delivered = _make_app()
    router = _router()
    router.register("bgm.library", lambda _params: {"items": []})

    rpc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc-query")
    total = QUERY_CAPACITY * 3
    try:
        for index in range(total):
            app._on_message(  # noqa: SLF001
                {"id": f"c{index}", "method": "bgm.library", "params": {"i": index}},
                router, router, rpc_executor, query_executor,
            )
            for _ in range(400):
                if len(delivered) > index:
                    break
                threading.Event().wait(0.01)
        errors = [item for item in delivered if "error" in item]
        assert errors == [], f"配额泄漏导致 busy：{errors[:1]}"
        assert len(delivered) == total
    finally:
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)


def test_handler_exception_does_not_leak_quota() -> None:
    """handler 抛异常时 finally 仍归还配额（否则一次失败永久少一个槽）。"""
    app, delivered = _make_app()
    router = _router()

    def boom(_params: dict) -> dict:
        raise RuntimeError("业务炸了")

    router.register("bgm.library", boom)

    rpc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc-query")
    try:
        for index in range(QUERY_CAPACITY + 2):
            app._on_message(  # noqa: SLF001
                {"id": f"c{index}", "method": "bgm.library", "params": {"i": index}},
                router, router, rpc_executor, query_executor,
            )
        for _ in range(400):
            if len(delivered) >= QUERY_CAPACITY + 2:
                break
            threading.Event().wait(0.01)
        # dispatch 兜底把异常转成 -32603 响应，而不是断连；配额应已归还。
        assert len(delivered) == QUERY_CAPACITY + 2
        assert all("error" in item for item in delivered)
        assert app._query_slots.acquire(blocking=False)  # noqa: SLF001
        app._query_slots.release()  # noqa: SLF001
    finally:
        app._connection = None  # noqa: SLF001
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)
