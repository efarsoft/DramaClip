"""ServiceApp 握手门禁：hello-ack 验证前不启动业务 reader。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip import service_app
from dramaclip.transport.connection import HandshakeError


class _FakeConnection:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.events: list[str] = []

    def send(self, _payload: dict[str, Any]) -> None:
        self.events.append("send")

    def wait_for_hello_ack(self, _version: int, *, timeout_s: float) -> dict[str, Any]:
        self.events.append("wait")
        raise HandshakeError("协议版本不匹配")

    def start_reader(self) -> None:
        self.events.append("reader")


class _ReadyConnection(_FakeConnection):
    def wait_for_hello_ack(self, _version: int, *, timeout_s: float) -> dict[str, Any]:
        self.events.append("wait")
        return {"app_version": "2.0.0", "protocol_version": 1}


def test_serve_starts_reader_only_after_valid_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _ReadyConnection()
    monkeypatch.setattr(service_app, "ServiceConnection", lambda *_a, **_k: connection)
    app = service_app.ServiceApp("127.0.0.1:0", "token")
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        app._serve(  # noqa: SLF001
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            rpc_executor,
            query_executor,
        )
    assert connection.events == ["send", "wait", "reader"]
    assert not app._stop.is_set()  # noqa: SLF001


def test_serve_does_not_start_reader_before_valid_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _FakeConnection()
    monkeypatch.setattr(service_app, "ServiceConnection", lambda *_a, **_k: connection)
    app = service_app.ServiceApp("127.0.0.1:0", "token")
    with (
        ThreadPoolExecutor(max_workers=1) as rpc_executor,
        ThreadPoolExecutor(max_workers=1) as query_executor,
    ):
        app._serve(  # noqa: SLF001
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            rpc_executor,
            query_executor,
        )
    assert connection.events == ["send", "wait"]
    assert app._stop.is_set()  # noqa: SLF001
