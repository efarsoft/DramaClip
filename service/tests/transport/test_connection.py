"""transport.connection：行分帧与地址解析（纯逻辑）。"""

from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest

from dramaclip.transport.connection import (
    FrameTooLargeError,
    HandshakeError,
    LineAssembler,
    ServiceConnection,
    parse_address,
    validate_hello_ack,
)


def test_parse_address_valid() -> None:
    assert parse_address("127.0.0.1:51800") == ("127.0.0.1", 51800)


def test_parse_address_rejects_invalid() -> None:
    for bad in ("", "localhost", "127.0.0.1", "host:abc", ":1234"):
        with pytest.raises(ValueError, match="非法服务地址"):
            parse_address(bad)


def test_single_complete_line() -> None:
    assembler = LineAssembler()
    assert assembler.feed(b'{"a":1}\n') == ['{"a":1}']


def test_line_split_across_chunks() -> None:
    assembler = LineAssembler()
    assert assembler.feed(b'{"js') == []
    assert assembler.feed(b'onrpc":"2.0"}\n') == ['{"jsonrpc":"2.0"}']


def test_multiple_lines_in_one_chunk() -> None:
    assembler = LineAssembler()
    lines = assembler.feed(b'{"a":1}\n{"b":2}\n{"c":3}\n')
    assert lines == ['{"a":1}', '{"b":2}', '{"c":3}']


def test_empty_lines_skipped_and_partial_kept() -> None:
    assembler = LineAssembler()
    assert assembler.feed(b'{"a":1}\n\n{"b":2}\n{"part') == ['{"a":1}', '{"b":2}']
    assert assembler.feed(b'ial":true}\n') == ['{"partial":true}']


def test_utf8_multibyte_split_across_chunks() -> None:
    assembler = LineAssembler()
    payload = '{"msg":"中文"}\n'.encode()
    half = len(payload) // 2
    assert assembler.feed(payload[:half]) == []
    assert assembler.feed(payload[half:]) == ['{"msg":"中文"}']


def test_feed_rejects_incomplete_line_over_limit() -> None:
    # 回归钉：旧 LineAssembler 无上限，半帧洪水可无限撑大缓冲；与桌面端 ndjson 同口径补齐
    assembler = LineAssembler(max_bytes=16)
    with pytest.raises(FrameTooLargeError):
        assembler.feed(b"x" * 17)


def test_feed_overflow_clears_state() -> None:
    assembler = LineAssembler(max_bytes=16)
    with pytest.raises(FrameTooLargeError):
        assembler.feed(b"x" * 17)
    assert assembler.feed(b'{"a":1}\n') == ['{"a":1}']


def test_feed_accumulates_across_chunks_before_overflow() -> None:
    assembler = LineAssembler(max_bytes=16)
    assert assembler.feed(b"a" * 10) == []
    with pytest.raises(FrameTooLargeError):
        assembler.feed(b"b" * 7)


def test_feed_allows_line_exactly_at_limit_and_rejects_one_more() -> None:
    # 整行含换行 ≤ max_bytes 才放行：15 字节正文 + 换行 = 16（放行）；16 + 换行 = 17（拒）
    assembler = LineAssembler(max_bytes=16)
    assert assembler.feed(b"x" * 15 + b"\n") == [b"x".decode() * 15]
    with pytest.raises(FrameTooLargeError):
        assembler.feed(b"y" * 16 + b"\n")


def test_validate_hello_ack_accepts_version_one_and_rejects_version_two() -> None:
    ack = {"type": "hello-ack", "app_version": "2.0.0", "protocol_version": 1}
    assert validate_hello_ack(ack, 1) == {"app_version": "2.0.0", "protocol_version": 1}
    with pytest.raises(HandshakeError, match="协议版本不匹配"):
        validate_hello_ack({**ack, "protocol_version": 2}, 1)


@pytest.mark.parametrize(
    "ack",
    [
        {"type": "hello-ack", "protocol_version": 1},
        {"type": "hello-ack", "app_version": "2.0.0"},
        {"type": "hello-ack", "app_version": "", "protocol_version": 1},
        {"type": "hello-ack", "app_version": "2.0.0", "protocol_version": "1"},
        {"type": "hello-ack", "app_version": "2.0.0", "protocol_version": 1.0},
        {"type": "hello-ack", "app_version": "2.0.0", "protocol_version": True},
        {"type": "unexpected", "app_version": "2.0.0", "protocol_version": 1},
    ],
)
def test_validate_hello_ack_rejects_missing_or_dirty_fields(ack: dict[str, object]) -> None:
    with pytest.raises(HandshakeError):
        validate_hello_ack(ack, 1)


def test_validate_hello_ack_surfaces_peer_error_reason() -> None:
    with pytest.raises(HandshakeError, match="token 不匹配"):
        validate_hello_ack({"type": "hello-error", "reason": "token 不匹配"}, 1)


def test_wait_for_hello_ack_rejects_peer_error_and_bad_json() -> None:
    connection = object.__new__(ServiceConnection)
    connection._reader = io.BytesIO(  # noqa: SLF001
        b'{"type":"hello-error","reason":"token mismatch"}\n'
    )
    connection._sock = MagicMock()  # noqa: SLF001
    with pytest.raises(HandshakeError, match="token mismatch"):
        connection.wait_for_hello_ack(1, timeout_s=0.2)  # noqa: SLF001

    connection._reader = io.BytesIO(b"not-json\n")  # noqa: SLF001
    with pytest.raises(HandshakeError, match="不是合法 JSON"):
        connection.wait_for_hello_ack(1, timeout_s=0.2)  # noqa: SLF001


def test_wait_for_hello_ack_reads_one_line_and_restores_socket_timeout() -> None:
    connection = object.__new__(ServiceConnection)
    connection._reader = io.BytesIO(  # noqa: SLF001
        b'{"type":"hello-ack","app_version":"2.0.0","protocol_version":1}\n'
        b'{"jsonrpc":"2.0","id":"later"}\n'
    )
    connection._sock = MagicMock()  # noqa: SLF001
    ack = connection.wait_for_hello_ack(1, timeout_s=0.2)  # noqa: SLF001
    assert ack["protocol_version"] == 1
    assert connection._reader.readline() == b'{"jsonrpc":"2.0","id":"later"}\n'  # noqa: SLF001
    connection._sock.settimeout.assert_any_call(0.2)  # noqa: SLF001
    connection._sock.settimeout.assert_any_call(None)  # noqa: SLF001
