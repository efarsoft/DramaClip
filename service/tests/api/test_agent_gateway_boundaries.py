"""Agent HTTP 边界：慢 body、超长声明、并发配额与 dispatcher 错误映射。"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from dramaclip.api import agent_gateway
from dramaclip.transport.dispatcher import RpcDispatchBusy, RpcDispatchTimeout

_TOKEN = "boundary-token"


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:
        pass


@contextmanager
def _server(handler_cls: type[ThreadingHTTPServer]) -> Iterator[int]:
    server = _QuietServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _headers(port: int, length: int) -> bytes:
    return (
        "POST /tools/audit_copy HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Authorization: Bearer {_TOKEN}\r\n"
        f"Content-Length: {length}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")


def _recv_all(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def test_slow_body_times_out_with_408(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_gateway, "_BODY_READ_TIMEOUT_S", 0.2)
    handler_cls = agent_gateway.make_handler(_TOKEN, lambda: {})
    with (
        _server(handler_cls) as port,
        socket.create_connection(("127.0.0.1", port), timeout=3) as sock,
    ):
        sock.sendall(_headers(port, 100) + b'{"lines":')
        response = _recv_all(sock)
    assert b" 408 " in response.split(b"\r\n", 1)[0]


def test_huge_declared_body_is_rejected_without_unbounded_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_gateway, "_BODY_READ_TIMEOUT_S", 0.2)
    handler_cls = agent_gateway.make_handler(_TOKEN, lambda: {})
    with _server(handler_cls) as port:
        started = time.monotonic()
        with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
            sock.sendall(_headers(port, 1024 * 1024 * 1024))
            response = _recv_all(sock)
        assert time.monotonic() - started < 3
    assert b" 413 " in response.split(b"\r\n", 1)[0]


def test_slow_body_occupies_concurrency_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_gateway, "_GATEWAY_MAX_CONCURRENCY", 1)
    monkeypatch.setattr(agent_gateway, "_BODY_READ_TIMEOUT_S", 2.0)
    entered = threading.Event()
    original = agent_gateway._read_exact  # noqa: SLF001

    def observed(handler: Any, length: int) -> bytes:
        entered.set()
        return original(handler, length)

    monkeypatch.setattr(agent_gateway, "_read_exact", observed)
    handler_cls = agent_gateway.make_handler(_TOKEN, lambda: {})
    with (
        _server(handler_cls) as port,
        socket.create_connection(("127.0.0.1", port), timeout=3) as slow,
    ):
        slow.sendall(_headers(port, 100) + b'{"lines":')
        assert entered.wait(2), "慢 body 未进入读取路径"
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/tools/audit_copy",
            data=json.dumps({"lines": [], "slots": []}).encode("utf-8"),
            headers={"Authorization": f"Bearer {_TOKEN}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=3)
        assert exc.value.code == 503


class _BusyDispatcher:
    def call(self, request: Any, *, timeout_s: float | None = None) -> Any:
        raise RpcDispatchBusy("测试池已满")


class _TimeoutDispatcher:
    def call(self, request: Any, *, timeout_s: float | None = None) -> Any:
        raise RpcDispatchTimeout("测试执行超时")


@pytest.mark.parametrize(
    ("dispatcher", "expected"),
    [(_BusyDispatcher(), 503), (_TimeoutDispatcher(), 504)],
)
def test_dispatcher_errors_map_to_http_status(
    dispatcher: object, expected: int
) -> None:
    handler_cls = agent_gateway.make_handler(
        _TOKEN,
        lambda: {},
        dispatcher_provider=lambda: dispatcher,  # type: ignore[arg-type]
    )
    with _server(handler_cls) as port:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/tools/job_status",
            data=b'{"job_id":"j1"}',
            headers={"Authorization": f"Bearer {_TOKEN}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=3)
        assert exc.value.code == expected
