"""百炼原生接口的端点判定与归一：ASR / TTS 共用的一份地址口径。

百炼文档当前推荐业务空间专属域名：
``https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1``，
旧的 ``https://dashscope.aliyuncs.com/api/v1`` 仍可用。ASR/TTS 的
``base_url`` 既可能是这两种原生地址（空值 = 旧默认域名），也可能是
OpenAI 兼容端点；判定和拼接必须只有这一处，避免「界面按兼容端点存、
运行时却按百炼原生发」的两本账。
"""

from __future__ import annotations

from urllib.parse import urlsplit

#: 留空时的原生默认入口（华北 2·北京，兼容既有配置）。
DEFAULT_API_ROOT = "https://dashscope.aliyuncs.com/api/v1"

_NATIVE_HOST_SUFFIXES = (".maas.aliyuncs.com", ".dashscope.aliyuncs.com")
_NATIVE_HOSTS = frozenset(
    {
        "maas.aliyuncs.com",
        "dashscope.aliyuncs.com",
        "dashscope-intl.aliyuncs.com",
        "dashscope-us.aliyuncs.com",
    }
)


def is_dashscope_native(base_url: str) -> bool:
    """地址是否百炼原生接口：留空 = 默认百炼；专属域名或 dashscope 域 = 百炼。"""
    raw = base_url.strip()
    if raw == "":
        return True
    host = (urlsplit(raw).hostname or "").lower()
    return host in _NATIVE_HOSTS or host.endswith(_NATIVE_HOST_SUFFIXES)


def resolve_dashscope_endpoint(base_url: str, service_path: str) -> str:
    """把百炼地址归一成完整服务端点。

    接受三种写法：留空（旧默认域名）、``…/api/v1``、以及已经写全的
    ``…/api/v1{service_path}``。``…/compatible-mode/v1`` 等非原生路径
    明确拒绝——错拼成 OpenAI 兼容路径只会得到 404，不如当场说清。
    """
    raw = base_url.strip().rstrip("/")
    if raw == "":
        return f"{DEFAULT_API_ROOT}{service_path}"
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or parsed.netloc == "":
        raise ValueError("百炼接口地址必须是完整的 http:// 或 https:// 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("百炼接口地址不能内嵌用户名或密码，请使用 API Key 字段")
    if parsed.query or parsed.fragment:
        raise ValueError("百炼接口地址不能带查询参数或锚点")
    path = parsed.path.rstrip("/")
    if path.endswith(service_path):
        return raw
    if path.endswith("/api/v1"):
        return f"{raw}{service_path}"
    if path in {"", "/"}:
        return f"{raw}/api/v1{service_path}"
    raise ValueError(
        "百炼接口地址请填到 /api/v1（如 "
        "https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1）"
    )
