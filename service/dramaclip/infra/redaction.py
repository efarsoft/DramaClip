"""错误消息脱敏：用户响应擦除敏感细节，日志保留堆栈但擦除密钥。"""

from __future__ import annotations

import re
from typing import Any

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9_.-]{8,}|"
    r"(?:api[_-]?key|access[_-]?token|token|password|secret)\s*[=:]\s*[\"']?[^\s,\"'}]+)",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"'<>]+")
_POSIX_PATH_RE = re.compile(r"(?<![\w])/(?:[\w.-]+/)*[\w.-]+")


def redact_secrets(message: str) -> str:
    """只擦除密钥/令牌；路径与端点保留给服务端日志排查。"""
    return _SECRET_RE.sub("[REDACTED]", message)


def redact_sensitive(message: str) -> str:
    """用户可见错误：擦除密钥、端点与本机路径。"""
    redacted = redact_secrets(message)
    redacted = _URL_RE.sub("[ENDPOINT]", redacted)
    redacted = _WINDOWS_PATH_RE.sub("[PATH]", redacted)
    return _POSIX_PATH_RE.sub("[PATH]", redacted)


def redact_value(value: Any) -> Any:
    """递归擦除结构化数据中的密钥；保留字段、类型与其余内容。"""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            redact_secrets(key) if isinstance(key, str) else key: redact_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    return value
