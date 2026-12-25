"""百炼原生端点判定/归一：默认域名、业务空间专属域名与拒绝形态。"""

from __future__ import annotations

import pytest

from dramaclip.infra.dashscope_endpoint import (
    is_dashscope_native,
    resolve_dashscope_endpoint,
)

_PATH = "/services/aigc/multimodal-generation/generation"


def test_native_detection_accepts_default_and_workspace_hosts() -> None:
    assert is_dashscope_native("") is True
    assert is_dashscope_native("  ") is True
    assert is_dashscope_native("https://dashscope.aliyuncs.com/api/v1") is True
    assert is_dashscope_native(
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1"
    ) is True
    assert is_dashscope_native("https://api.siliconflow.cn/v1") is False
    assert is_dashscope_native("https://api.groq.com/openai/v1") is False
    assert is_dashscope_native("not-a-url") is False


def test_resolve_accepts_default_root_v1_and_full_endpoint() -> None:
    default = "https://dashscope.aliyuncs.com/api/v1"
    assert resolve_dashscope_endpoint("", _PATH) == f"{default}{_PATH}"
    ws = "https://ws.cn-beijing.maas.aliyuncs.com"
    assert resolve_dashscope_endpoint(ws, _PATH) == f"{ws}/api/v1{_PATH}"
    assert resolve_dashscope_endpoint(f"{ws}/api/v1", _PATH) == f"{ws}/api/v1{_PATH}"
    full = f"{ws}/api/v1{_PATH}"
    assert resolve_dashscope_endpoint(full, _PATH) == full


@pytest.mark.parametrize(
    "url",
    [
        "https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
        "file:///C:/private/audio.wav",
        "https://user:password@ws.cn-beijing.maas.aliyuncs.com/api/v1",
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1?x=1",
        "not-a-url",
    ],
)
def test_resolve_rejects_ambiguous_or_untrusted_urls(url: str) -> None:
    with pytest.raises(ValueError):
        resolve_dashscope_endpoint(url, _PATH)
