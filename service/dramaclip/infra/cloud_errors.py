"""云端调用失败的可聚合分类（性能/稳定性埋点用）。

各云端引擎常把底层 ``HTTPError``/``URLError`` 包一层 ``RuntimeError`` 再抛，
指标层只需要稳定的类别与 HTTP 状态码，不能拼错误正文（可能含端点、密钥片段或
用户数据）。分类沿 ``__cause__``/``__context__`` 因果链找最贴近传输层的异常，
全部识别不到时退回最外层异常类名，保证 error_kind 是低基数枚举/类名而非自由文本。
"""

from __future__ import annotations

import urllib.error
from collections.abc import Iterator

#: 因果链最大深度：防御自定义异常互相引用形成环，正常包装只有一两层。
_MAX_CHAIN_DEPTH = 8

#: 跨引擎失败计数的稳定桶；细分类（含异常类名）用于单条终态，逐次尝试计数归这些桶，
#: 避免指标键随异常类名无限膨胀。
FAILURE_BUCKETS = (
    "rate_limited",
    "http_5xx",
    "http_4xx",
    "timeout",
    "network",
    "other",
)


def _iter_chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    depth = 0
    while current is not None and depth < _MAX_CHAIN_DEPTH:
        marker = id(current)
        if marker in seen:
            break
        seen.add(marker)
        yield current
        depth += 1
        nxt = current.__cause__
        if nxt is None and not current.__suppress_context__:
            nxt = current.__context__
        current = nxt


def classify_cloud_error(exc: BaseException) -> tuple[str, int | None]:
    """返回 ``(error_kind, http_status)``；http_status 仅 HTTP 错误有值。

    kind 取值：``rate_limited``(429)、``http_5xx``、``http_4xx``、``http_error``、
    ``timeout``、``network``，或最外层异常的类名（如 ``ValueError``）。
    """
    http_status: int | None = None
    network_like = False
    timeout_like = False

    for node in _iter_chain(exc):
        # HTTPError 是 URLError 子类，必须先判；它代表服务端已应答（含 429/5xx），
        # 不是连不上的网络错误。
        if isinstance(node, urllib.error.HTTPError):
            code = int(getattr(node, "code", 0) or 0)
            http_status = code or None
            if code == 429:
                return "rate_limited", http_status
            if 500 <= code < 600:
                return "http_5xx", http_status
            if 400 <= code < 500:
                return "http_4xx", http_status
            return "http_error", http_status
        if isinstance(node, TimeoutError):
            timeout_like = True
        elif isinstance(node, urllib.error.URLError):
            reason = getattr(node, "reason", None)
            if isinstance(reason, TimeoutError):
                timeout_like = True
            else:
                network_like = True
        elif isinstance(node, OSError):
            network_like = True

    if timeout_like:
        return "timeout", http_status
    if network_like:
        return "network", http_status
    return type(exc).__name__, http_status


def bucket_for_kind(kind: str) -> str:
    """把 :func:`classify_cloud_error` 的细分类归并到稳定计数桶。

    未知异常类名与罕见 ``http_error`` 统一进 ``other``；单条事件的终态字段仍可保留
    细分类，这里只用于可跨版本聚合的逐次尝试计数。
    """
    return kind if kind in FAILURE_BUCKETS else "other"
