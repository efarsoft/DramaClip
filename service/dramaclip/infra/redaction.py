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


def redact_secrets(message: str) -> str:
    """只擦除密钥/令牌；路径与端点保留给服务端日志排查。"""
    return _SECRET_RE.sub("[REDACTED]", message)


def redact_sensitive(message: str) -> str:
    """用户可见错误：擦除密钥与端点；本机路径保留。

    路径不擦（2026-12-07 改）：这是本机桌面应用，报错里的路径是用户自己的文件，
    「模型目录不存在：[PATH]」等于没说——参数类报错要回答的正是「哪个文件/目录
    怎么了」。旧正则遇到带空格的路径还会擦一半留一半（「[PATH] 解说\\第3集.mp4」）。
    架构决策记录约束的是「日志与错误信息不得回显密钥」，不含路径。
    """
    return _URL_RE.sub("[ENDPOINT]", redact_secrets(message))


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
