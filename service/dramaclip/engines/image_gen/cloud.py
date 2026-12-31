"""OpenAI 兼容图片生成 / 编辑端点：封面增强只读套餐（/images/generations、/images/edits）。

只做最小传输：拼端点、发请求、解 b64_json 或下载 url。重试与预算由调用点决定，
本模块对 HTTP 错误如实抛出 ImageGenError，并在错误文本里擦除密钥。
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from dramaclip.infra.openai_http import (
    auth_headers,
    json_body,
    mask_key,
    multipart_body,
    read_error_body,
)

#: 云端图片接口默认超时：图片生成/编辑通常比文本慢一个量级。
DEFAULT_TIMEOUT_S = 120.0
#: OpenAI 兼容图片接口的常用竖图尺寸（2:3）；落盘前再按平台画幅裁切。
DEFAULT_SIZE = "1024x1536"

_SUFFIXES = (
    "/images/generations",
    "/images/edits",
    "/chat/completions",
    "/models",
)


class ImageGenError(RuntimeError):
    """图片生成端点的可读错误（密钥已擦除）。"""


def images_endpoint(base_url: str, operation: str) -> str:
    """配置地址 → /images/{operation} 完整端点；已写完整路径的原样归一。"""
    raw = base_url.strip().rstrip("/")
    for suffix in _SUFFIXES:
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return f"{raw}/images/{operation}"


def _post(
    url: str,
    api_key: str,
    body: bytes,
    content_type: str,
    timeout_s: float,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=body,
        headers=auth_headers(api_key, content_type=content_type),
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = mask_key(read_error_body(exc, limit=400), api_key)
        raise ImageGenError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ImageGenError(mask_key(f"连接失败: {exc}", api_key)) from exc
    except OSError as exc:
        raise ImageGenError(mask_key(f"请求失败: {exc}", api_key)) from exc
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise ImageGenError("图片接口返回的不是 JSON") from exc
    if not isinstance(data, dict):
        raise ImageGenError("图片接口响应格式异常")
    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("code") or "未知错误")
        raise ImageGenError(mask_key(message[:400], api_key))
    if isinstance(error, str) and error.strip():
        raise ImageGenError(mask_key(error[:400], api_key))
    return data


def _download(url: str, timeout_s: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "DramaClip"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return bytes(response.read())
    except (urllib.error.URLError, OSError) as exc:
        raise ImageGenError(f"下载生成图片失败: {exc}") from exc


def _decode(payload: dict[str, Any], api_key: str, timeout_s: float) -> list[bytes]:
    items = payload.get("data")
    if items is None and isinstance(payload.get("output"), dict):
        items = payload["output"].get("results") or payload["output"].get("data")
    if not isinstance(items, list) or not items:
        raise ImageGenError("图片接口响应未返回图片")
    images: list[bytes] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        b64 = item.get("b64_json")
        if isinstance(b64, str) and b64.strip():
            try:
                images.append(base64.b64decode(b64))
            except (ValueError, TypeError) as exc:
                raise ImageGenError(f"图片 b64_json 解码失败: {exc}") from exc
            continue
        url = item.get("url")
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            images.append(_download(url, timeout_s))
    if not images:
        raise ImageGenError("图片接口响应里没有可用的图片数据")
    if not images[0]:
        raise ImageGenError("图片接口返回了空图片")
    return images


def _require(base_url: str, api_key: str, model: str) -> None:
    missing = [
        name
        for name, value in (("base_url", base_url), ("api_key", api_key), ("model", model))
        if not value.strip()
    ]
    if missing:
        raise ImageGenError("图片生成配置不全，缺 " + "、".join(missing))


def generate_image(
    *,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    size: str = DEFAULT_SIZE,
    n: int = 1,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[bytes]:
    """文生图：POST /images/generations，返回图片字节列表。"""
    _require(base_url, api_key, model)
    body = json_body(
        {
            "model": model.strip(),
            "prompt": prompt,
            "size": size,
            "n": max(1, int(n)),
            "response_format": "b64_json",
        }
    )
    payload = _post(
        images_endpoint(base_url, "generations"),
        api_key.strip(),
        body,
        "application/json",
        timeout_s,
    )
    return _decode(payload, api_key.strip(), timeout_s)


def edit_image(
    *,
    base_url: str,
    api_key: str,
    model: str,
    image_path: Path,
    prompt: str,
    size: str = DEFAULT_SIZE,
    n: int = 1,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[bytes]:
    """图生图：POST /images/edits（multipart 上传参考帧），返回图片字节列表。"""
    _require(base_url, api_key, model)
    if not image_path.is_file():
        raise ImageGenError(f"参考帧不存在: {image_path}")
    fields = [
        ("model", model.strip()),
        ("prompt", prompt),
        ("size", size),
        ("n", str(max(1, int(n)))),
        ("response_format", "b64_json"),
    ]
    content_type_guess = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    body, content_type = multipart_body(
        fields,
        image_path,
        file_field="image",
        file_content_type=content_type_guess,
    )
    payload = _post(
        images_endpoint(base_url, "edits"),
        api_key.strip(),
        body,
        content_type,
        timeout_s,
    )
    return _decode(payload, api_key.strip(), timeout_s)


__all__ = [
    "DEFAULT_SIZE",
    "DEFAULT_TIMEOUT_S",
    "ImageGenError",
    "edit_image",
    "generate_image",
    "images_endpoint",
]
