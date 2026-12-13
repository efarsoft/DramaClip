"""TTS 内容缓存身份：试听、长文工具与 narration 导出共用同一套判据。

敏感配置只进入哈希前驱，不进入文件名或日志。默认本地 ``auto`` 返回空身份，
保持历史缓存键逐字节兼容；显式设备或任一云端配置进入新的身份命名空间。
"""

from __future__ import annotations

import hashlib
import json

#: 落盘格式版本：进了缓存键与工作文件名，换代即让旧产物失效。
#: 2026-12-10 起配音统一经 `local_bridge.finalize_audio` 编成 96kbps mp3
#: （此前短句是 worker 原生 32kbps、长文本是 PCM 冒 `.mp3`）——音质与容器都变了，
#: 旧缓存必须重合成，否则改了编码也只对新句子生效，片子里的音色照样是两档。
_AUDIO_FORMAT_REV = "mp3-96k-v1"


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
    profile: str = "",
) -> str:
    identity = service_identity(api_key, model, base_url, device)
    if identity:
        preimage = f"{engine}|{voice}|{text}|{identity}"
    else:
        # 历史键兼容：默认本地 auto 仍走原来的完整字段顺序。
        preimage = f"{engine}|{voice}|{text}|{device}|{model}|{api_key}|{base_url}"
    # 音色卡身份：只在绑了卡时追加——没绑卡的历史缓存逐字节不变（不白重合成）。
    if profile:
        preimage = f"{preimage}|profile={profile}"
    return hashlib.sha1(preimage.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def preview_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
    profile: str = "",
) -> str:
    digest = _preview_digest(engine, voice, text, device, model, api_key, base_url, profile)
    return f"preview-{engine}-{digest}"


def tools_key(
    engine: str,
    voice: str,
    text: str,
    device: str,
    model: str,
    api_key: str = "",
    base_url: str = "",
    profile: str = "",
) -> str:
    digest = _preview_digest(engine, voice, text, device, model, api_key, base_url, profile)
    return f"tools-tts-{engine}-{digest}"


def _with_profile(base: str, profile: str) -> str:
    """把音色卡身份插在 `fmt` 之前：同一段声音、同一格式，换卡才是新键。"""
    return f"{base}|profile={profile}" if profile else base


def narration_cache_key(
    text: str,
    engine_name: str,
    voice: str,
    speed: str,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> str:
    """缓存键：`text|engine|voice|speed[|emo=..][|profile=id8@fp8]|fmt=..`。

    emo 只在非空时进键——历史缓存的键逐字节不变（存量音频不白重合成），
    换了情绪才进新命名空间（同一句不同情绪必须是两份音频）。profile 同理：
    没绑音色卡时键一字不变，绑了才是新命名空间（换卡必须重合成）。
    """
    base = f"{text}|{engine_name}|{voice}|{speed}"
    if emo:
        base = f"{base}|emo={emo}"
    base = _with_profile(base, profile)
    base = f"{base}|fmt={_AUDIO_FORMAT_REV}"
    preimage = f"{base}|{identity}" if identity else base
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


def narration_audio_digest(
    text: str,
    voice: str,
    engine: str,
    speed: str,
    identity: str = "",
    emo: str = "",
    profile: str = "",
) -> str:
    """工作目录文件名摘要：与缓存键同一口径（情绪与音色卡身份非空才进哈希）。"""
    base = f"{text}|{voice}|{engine}|{speed}"
    if emo:
        base = f"{base}|emo={emo}"
    base = _with_profile(base, profile)
    base = f"{base}|fmt={_AUDIO_FORMAT_REV}"
    preimage = f"{base}|{identity}" if identity else base
    return hashlib.sha1(preimage.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
