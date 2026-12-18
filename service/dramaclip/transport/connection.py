"""本地套接字客户端：127.0.0.1 环回 TCP + NDJSON 分帧（ADR-002 修订版）。
"""

from __future__ import annotations

import contextlib
import json
import logging
import socket
import sys
import threading
from collections.abc import Callable
from typing import Any

MAX_LINE_BYTES = 16 * 1024 * 1024
_READ_CHUNK = 65536
_CONNECT_TIMEOUT_S = 10.0

_LOGGER = logging.getLogger(__name__)

MessageHandler = Callable[[dict[str, Any]], None]
DisconnectHandler = Callable[[], None]


class HandshakeError(RuntimeError):
    """握手未通过：连接不得进入业务读取。"""


class FrameTooLargeError(RuntimeError):
    """入站未完成行超字节上限：残帧不再可信，调用方必须断连。

    与出站 ``send`` 的整行上限同口径（正文 + 换行 ≤ ``MAX_LINE_BYTES``）——
    对端持续发送不含换行的字节流时，缓冲不再无限增长。
    """


def validate_hello_ack(payload: Any, expected_protocol_version: int) -> dict[str, Any]:
    """校验桌面端确认帧；版本/类型/字段不合格即 fail-closed。"""
    if not isinstance(payload, dict):
        raise HandshakeError("hello-ack 必须是 JSON 对象")
    if payload.get("type") == "hello-error":
        raise HandshakeError(f"桌面端拒绝握手: {payload.get('reason') or '未知原因'}")
    if payload.get("type") != "hello-ack":
        raise HandshakeError("期望 hello-ack")
    app_version = payload.get("app_version")
    protocol_version = payload.get("protocol_version")
    if not isinstance(app_version, str) or not app_version.strip():
        raise HandshakeError("hello-ack.app_version 必须是非空字符串")
    if type(protocol_version) is not int:
        raise HandshakeError("hello-ack.protocol_version 必须是整数")
    if protocol_version != expected_protocol_version:
        raise HandshakeError(
            f"协议版本不匹配：桌面={protocol_version}，服务期望={expected_protocol_version}"
        )
    return {"app_version": app_version, "protocol_version": protocol_version}


def parse_address(address: str) -> tuple[str, int]:
    """'127.0.0.1:51800' → ('127.0.0.1', 51800)。"""
    host, _, port_text = address.rpartition(":")
    if not host or not port_text.isdigit():
        raise ValueError(f"非法服务地址: {address}")
    return host, int(port_text)


class LineAssembler:
    """字节流 → 完整行（跨块缓冲，跳过空行）。纯逻辑，单测覆盖。

    未完成行的累计字节数超上限立即抛 ``FrameTooLargeError``：只在上限处放行整行的话，
    对端持续发送不含换行的字节流会把缓冲无限撑大（与桌面端 ``ndjson.ts`` 同口径）。
    """

    def __init__(self, max_bytes: int = MAX_LINE_BYTES) -> None:
        self._buffer = bytearray()
        self._max_bytes = max_bytes

    def feed(self, chunk: bytes) -> list[str]:
        self._buffer.extend(chunk)
        if len(self._buffer) > self._max_bytes:
            self._buffer.clear()
            raise FrameTooLargeError(f"入站未完成行超过 {self._max_bytes} 字节上限")
        lines: list[str] = []
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            line = self._buffer[:newline].decode("utf-8")
            del self._buffer[: newline + 1]
            if line:
                lines.append(line)
        return lines


class ServiceConnection:
    """连接 Electron 主进程（服务端），后台线程读取入站消息。
    """

    def __init__(
        self,
        address: str,
        on_message: MessageHandler,
        on_disconnect: DisconnectHandler,
    ) -> None:
        self._address = address
        self._on_message = on_message
        self._on_disconnect = on_disconnect
        self._write_lock = threading.Lock()
        self._closed = False
        self._sock = socket.create_connection(parse_address(address), timeout=_CONNECT_TIMEOUT_S)
        # TCP keepalive：连接静默断裂（防火墙/NAT/端口回收）30s 内可检测并触发
        # on_disconnect → 主进程重生服务。此前无 keepalive，断管后 ipc-reader
        # 永远阻塞在 readinto、RPC 全超时、进程活着但完全不响应（py-spy 实锤）。
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if sys.platform == "win32":
            # 探活节奏（10s 空闲起探、3s 间隔）走 Windows 专属的 SIO_KEEPALIVE_VALS；
            # 其余平台没有 socket.ioctl，只留上面的开关（系统默认节奏）。
            self._sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10_000, 3_000))
        self._sock.settimeout(None)
        self._reader = self._sock.makefile("rb", buffering=0)
        self._writer = self._sock.makefile("wb", buffering=0)

    @property
    def address(self) -> str:
        return self._address

    def start_reader(self) -> None:
        threading.Thread(target=self._read_loop, name="ipc-reader", daemon=True).start()

    def wait_for_hello_ack(
        self, expected_protocol_version: int, *, timeout_s: float = 10.0
    ) -> dict[str, Any]:
        """读取并校验唯一确认帧；成功前调用方不得启动业务 reader。"""
        try:
            self._sock.settimeout(timeout_s)
        except OSError as exc:
            raise HandshakeError(f"设置握手超时失败: {exc}") from exc
        try:
            line = self._reader.readline(MAX_LINE_BYTES + 1)
            if not line:
                raise HandshakeError("握手确认前连接断开")
            if len(line) > MAX_LINE_BYTES or not line.endswith(b"\n"):
                raise HandshakeError("hello-ack 行超长或不完整")
            try:
                payload = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise HandshakeError("hello-ack 不是合法 JSON") from exc
            return validate_hello_ack(payload, expected_protocol_version)
        except (OSError, TimeoutError) as exc:
            raise HandshakeError(f"等待 hello-ack 超时或连接失败: {exc}") from exc
        finally:
            with contextlib.suppress(OSError):
                self._sock.settimeout(None)

    def send(self, payload: dict[str, Any]) -> None:
        """发送一行 JSON。写锁保证行原子性；超限消息直接抛错。"""
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        if len(line) > MAX_LINE_BYTES:
            raise ValueError(f"出站消息超过 {MAX_LINE_BYTES} 字节上限")
        with self._write_lock:
            view = memoryview(line)
            while view:
                written = self._writer.write(view)
                if written is None or written <= 0:
                    raise OSError("套接字写入失败")
                view = view[written:]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._reader.close()
            self._writer.close()
        finally:
            self._sock.close()

    def _read_loop(self) -> None:
        assembler = LineAssembler()
        try:
            while True:
                chunk = self._reader.read(_READ_CHUNK)
                if not chunk:
                    break
                for line in assembler.feed(chunk):
                    self._dispatch_line(line)
        except OSError:
            pass
        except FrameTooLargeError:
            _LOGGER.warning("入站帧超上限，主动断连", exc_info=True)
        finally:
            self._on_disconnect()

    def _dispatch_line(self, line: str) -> None:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return  # 对端为受信主进程；坏行跳过，靠心跳兜底判定连接健康
        self._on_message(payload)
