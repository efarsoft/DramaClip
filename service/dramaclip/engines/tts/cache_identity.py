"""TTS 内容缓存身份：试听、长文工具与 narration 导出共用同一套判据。

敏感配置只进入哈希前驱，不进入文件名或日志。默认本地 ``auto`` 返回空身份，
保持历史缓存键逐字节兼容；显式设备或任一云端配置进入新的身份命名空间。
"""

from __future__ import annotations

import hashlib
import json


def service_identity(
    api_key: str = "",
    model: str = "",
    base_url: str = "",
    device: str = "auto",
) -> str:
    """返回不可逆的服务/设备身份；默认本地 auto 为空串。"""
    api_key = str(api_key or "").strip()
    model = str(model or "").strip()
    base_url = str(base_url or "").strip()
    device = str(device or "auto").strip().lower() or "auto"
    if not api_key and not model and not base_url and device == "auto":
        return ""
    payload = json.dumps(
        [api_key, model, base_url, device], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _preview_digest(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str,
    base_url: str,
) -> str:
    identity = service_identity(api_key, model, base_url, device)
    if identity:
        preimage = f"{engine}|{voice}|{text}|{identity}"
    else:
        # 历史键兼容：默认本地 auto 仍走原来的完整字段顺序。
        preimage = f"{engine}|{voice}|{text}|{device}|{model}|{api_key}|{base_url}"
    return hashlib.sha1(preimage.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def preview_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
) -> str:
    digest = _preview_digest(engine, voice, text, device, model, api_key, base_url)
    return f"preview-{engine}-{digest}"


def tools_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
) -> str:
    digest = _preview_digest(engine, voice, text, device, model, api_key, base_url)
    return f"tools-tts-{engine}-{digest}"


def narration_cache_key(
    text: str, engine_name: str, voice: str, speed: str, identity: str = ""
) -> str:
    base = f"{text}|{engine_name}|{voice}|{speed}"
    preimage = f"{base}|{identity}" if identity else base
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


def narration_audio_digest(
    text: str, voice: str, engine: str, speed: str, identity: str = ""
) -> str:
    base = f"{text}|{voice}|{engine}|{speed}"
    preimage = f"{base}|{identity}" if identity else base
    return hashlib.sha1(preimage.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
