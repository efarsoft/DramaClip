"""ASR 云端端点形态：百炼原生地址=百炼云端，其余地址=标准 OpenAI 音频转写。

单独成文件是为了让 runtime（构建引擎）、engine_configs（启用镜像）和
自检共用同一份判定，避免「界面按兼容端点存、运行时仍走 SDK」的两本账。
"""

from __future__ import annotations

from urllib.parse import urlsplit

from dramaclip.infra.dashscope_endpoint import is_dashscope_native

_TRANSCRIPTIONS_SUFFIX = "/audio/transcriptions"


def _validate_http_url(raw: str) -> None:
    """云端端点只允许 HTTP(S)，拒绝 file:// 与 URL 内嵌凭据。"""
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or parsed.netloc == "":
        raise ValueError("ASR 云端接口地址必须是完整的 http:// 或 https:// 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("ASR 云端接口地址不能内嵌用户名或密码，请使用 API Key 字段")


def cloud_engine_for_endpoint(base_url: str) -> str:
    """百炼原生地址（含留空）→ dashscope_cloud，其余 → openai_compat_asr。"""
    return "dashscope_cloud" if is_dashscope_native(base_url) else "openai_compat_asr"


def resolve_transcription_endpoint(base_url: str) -> str:
    """把用户填的 base_url 归一成完整转写端点。

    接受四种写法：空（调用方应拒绝）、Workspace/服务根地址、以 /v1 结尾的
    兼容地址、以及已经写全的 ``/audio/transcriptions``。不在 URL 里塞 key，
    也不猜服务商私有路径。
    """
    raw = base_url.strip().rstrip("/")
    if raw == "":
        return ""
    _validate_http_url(raw)
    if raw.endswith(_TRANSCRIPTIONS_SUFFIX):
        return raw
    if raw.endswith("/v1"):
        return f"{raw}{_TRANSCRIPTIONS_SUFFIX}"
    if raw.endswith("/openai"):
        return f"{raw}/v1{_TRANSCRIPTIONS_SUFFIX}"
    # 根地址（如 https://api.openai.com）补 /v1；带其它路径的地址按原样接，
    # 让自建网关自己决定前缀——猜错路径比让用户填全更难排查。
    if "://" in raw and raw.split("://", 1)[1].count("/") == 0:
        return f"{raw}/v1{_TRANSCRIPTIONS_SUFFIX}"
    return f"{raw}{_TRANSCRIPTIONS_SUFFIX}"
