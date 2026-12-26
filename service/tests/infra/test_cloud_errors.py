"""云端异常分类：沿因果链识别限流/HTTP/网络/超时，且不读错误正文。"""

from __future__ import annotations

import urllib.error

from dramaclip.infra.cloud_errors import bucket_for_kind, classify_cloud_error


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://example.invalid/x", code, f"status {code}", {}, None
    )


def test_rate_limit_and_status() -> None:
    assert classify_cloud_error(_http_error(429)) == ("rate_limited", 429)


def test_server_and_client_errors() -> None:
    assert classify_cloud_error(_http_error(503)) == ("http_5xx", 503)
    assert classify_cloud_error(_http_error(400)) == ("http_4xx", 400)


def test_wrapped_http_error_keeps_status() -> None:
    wrapped = RuntimeError("云端转写失败")
    try:
        raise wrapped from _http_error(429)
    except RuntimeError as exc:
        assert classify_cloud_error(exc) == ("rate_limited", 429)


def test_connection_refused_is_network() -> None:
    err = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
    assert classify_cloud_error(err) == ("network", None)


def test_timeout_via_url_reason() -> None:
    err = urllib.error.URLError(TimeoutError("timed out"))
    assert classify_cloud_error(err) == ("timeout", None)


def test_bare_timeout_error() -> None:
    assert classify_cloud_error(TimeoutError()) == ("timeout", None)


def test_unknown_error_uses_class_name() -> None:
    assert classify_cloud_error(ValueError("缺少 API Key")) == ("ValueError", None)


def test_cause_cycle_terminates() -> None:
    first = RuntimeError("a")
    second = RuntimeError("b")
    first.__cause__ = second
    second.__cause__ = first
    # 不应死循环，退回最外层类名。
    assert classify_cloud_error(first) == ("RuntimeError", None)


def test_bucket_maps_known_kinds_and_merges_class_names() -> None:
    assert bucket_for_kind("rate_limited") == "rate_limited"
    assert bucket_for_kind("http_5xx") == "http_5xx"
    assert bucket_for_kind("timeout") == "timeout"
    # 罕见 3xx HTTP 分类与任意异常类名都归 other，避免指标键随类名膨胀。
    assert bucket_for_kind("http_error") == "other"
    assert bucket_for_kind("ValueError") == "other"
