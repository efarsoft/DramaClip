"""MCP stdio bridge：协议握手、工具清单、转发参数与错误面。"""

from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramaclip.api import agent_gateway
from tools import mcp_server


def test_tool_routes_cover_every_gateway_endpoint() -> None:
    routes = agent_gateway._routes(lambda: {}, None, None)
    assert {path for path, _timeout in mcp_server.TOOL_ROUTES.values()} == set(routes)
    assert {tool["name"] for tool in mcp_server._TOOLS} == set(mcp_server.TOOL_ROUTES)


def test_initialize_and_tools_list() -> None:
    server = mcp_server.McpServer("http://127.0.0.1:1", "t")
    init = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }
    )
    assert init is not None
    result = init["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["serverInfo"]["name"] == "dramaclip"
    assert "tools" in result["capabilities"]

    listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed is not None
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert "dramaclip_produce_chain" in names
    assert len(names) == len(mcp_server.TOOL_ROUTES)


def test_notification_gets_no_response() -> None:
    server = mcp_server.McpServer("http://127.0.0.1:1", "t")
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_call_forwards_json_body_and_wraps_result(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_call(
        base_url: str,
        token: str,
        path: str,
        arguments: dict[str, Any],
        timeout_s: float = 60.0,
    ) -> Any:
        captured.update(
            base_url=base_url, token=token, path=path, arguments=arguments, timeout_s=timeout_s
        )
        return {"passed": True}

    monkeypatch.setattr(mcp_server, "call_gateway", fake_call)
    server = mcp_server.McpServer("http://127.0.0.1:8340", "secret")
    body = {"lines": [{"id": "s1", "text": "文案"}], "slots": []}
    response = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "dramaclip_audit_copy", "arguments": body},
        }
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"]) == {"passed": True}
    assert captured == {
        "base_url": "http://127.0.0.1:8340",
        "token": "secret",
        "path": "/tools/audit_copy",
        "arguments": body,
        "timeout_s": 60.0,
    }


def test_unknown_tool_and_gateway_error_are_tool_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    server = mcp_server.McpServer("http://127.0.0.1:1", "t")
    unknown = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "dramaclip_nope", "arguments": {}},
        }
    )
    assert unknown is not None
    assert unknown["result"]["isError"] is True

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise mcp_server.GatewayError("网关未启用")

    monkeypatch.setattr(mcp_server, "call_gateway", fail)
    failed = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "dramaclip_job_status", "arguments": {"job_id": "j1"}},
        }
    )
    assert failed is not None
    assert failed["result"]["isError"] is True
    assert "网关未启用" in failed["result"]["content"][0]["text"]


class _StubHandler(BaseHTTPRequestHandler):
    captured: dict[str, Any] = {}

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:  # noqa: N802 - http.server 命名约定
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).captured = {
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": body,
        }
        payload = json.dumps({"job": {"id": body.get("job_id"), "status": "completed"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def test_call_gateway_adds_bearer_token_and_parses_json() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        result = mcp_server.call_gateway(
            url, "secret", "/tools/job_status", {"job_id": "j1"}, timeout_s=5
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
    assert result == {"job": {"id": "j1", "status": "completed"}}
    assert _StubHandler.captured == {
        "path": "/tools/job_status",
        "auth": "Bearer secret",
        "body": {"job_id": "j1"},
    }


def test_call_gateway_requires_token() -> None:
    with pytest.raises(mcp_server.GatewayError, match="DRAMACLIP_AGENT_TOKEN"):
        mcp_server.call_gateway("http://127.0.0.1:1", "", "/tools/job_status", {})


def test_resolve_config_reads_local_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = sqlite3.connect(tmp_path / "data.db")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany(
        "INSERT INTO settings VALUES (?, ?)",
        [
            ("agent_gateway.port", "8341"),
            ("agent_gateway.token", "db-token"),
        ],
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("DRAMACLIP_DATA", str(tmp_path))
    for name in ("DRAMACLIP_AGENT_URL", "DRAMACLIP_AGENT_PORT", "DRAMACLIP_AGENT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert mcp_server.resolve_config() == ("http://127.0.0.1:8341", "db-token")
    monkeypatch.setenv("DRAMACLIP_AGENT_URL", "http://127.0.0.1:9999/")
    monkeypatch.setenv("DRAMACLIP_AGENT_TOKEN", "env-token")
    assert mcp_server.resolve_config() == ("http://127.0.0.1:9999", "env-token")
