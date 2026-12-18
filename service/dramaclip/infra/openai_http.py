"""OpenAI 兼容传输原语：鉴权头、JSON 请求体、错误体、multipart 的单点装配。

分工与 ``net.py`` 明确：net.py 管「到不到得了」（进程级代理看门与直连兜底），
本模块管「发得对不对」（单次请求的头与体装配）。重试与错误分类仍归各引擎——
LLM 调用无副作用可重试、计费合成不可重发，机制在此、裁决在调用点。

各调用点继续直接使用 ``urllib.request.urlopen``：net.py 换掉的是全局 opener，
只要还走 urllib 就在看门与传感器覆盖之内，这条约束是本模块存在的前提。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

#: 密钥在对外错误文本里的统一替身（与 infra.redaction 的擦除记号同字面）
REDACTED = "[REDACTED]"


def chat_endpoint(base_url: str) -> str:
    """配置地址 → chat/completions 完整端点：裁尾斜杠后接路径，已写全的原样放行。

    口径与收口前的各调用点一致——base_url 由用户填成含版本段的地址（``…/v1``、
    百炼式 ``…/compatible-mode/v1``），本函数不猜路径前缀、不替裸域名补 ``/v1``：
    猜错前缀比让用户填全更难排查，也不让「连通性测试」与「实际跑」落在不同 URL 上。
    """
    base = base_url.strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def json_body(payload: dict[str, Any]) -> bytes:
    """请求体按 UTF-8 原样编码中文，不做 ``\\uXXXX`` 转义。

    默认 ``ensure_ascii=True`` 会把每个汉字写成 6 字节转义序列：同一份选题
    请求转义后 94539B、不转义 52830B，多出来的四成全是转义符。实测带转义的
    体积对上 DeepSeek 网关反复 550 / 401（Authentication Fails governor），
    同一 prompt 去转义后一次 200。云端链路统一去转义，一个调用点都不例外。
    """
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def auth_headers(
    api_key: str,
    *,
    content_type: str = "application/json",
    accept: str | None = None,
) -> dict[str, str]:
    """Bearer + JSON 内容头；密钥为空则省略鉴权头（是否允许无钥是调用点的裁决）。"""
    headers = {"Content-Type": content_type}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if accept is not None:
        headers["Accept"] = accept
    return headers


def mask_key(text: str, api_key: str) -> str:
    """错误文本里的本密钥整串替换。

    厂商错误体可能回显 Authorization 头原样；自定义网关的密钥未必长
    ``sk-`` 的样子，只靠 ``infra.redaction`` 的模式匹配兜不住这种，必须拿
    本密钥做字面替换。空 key 不动作（否则会把空串插进每处）。"""
    if not text or not api_key:
        return text
    return text.replace(api_key, REDACTED)


def read_error_body(exc: urllib.error.HTTPError, *, limit: int | None = None) -> str:
    """HTTP 错误体只读得到一次：缓存到异常对象上，判限流与拼报错共用同一份。

    默认不截断，展示多少由调用点定——错误分类要看全文，用户文案要短。"""
    cached = getattr(exc, "_dramaclip_body", None)
    if cached is not None:
        body = str(cached)
    else:
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            body = str(exc)
        exc._dramaclip_body = body  # type: ignore[attr-defined]
    return body[:limit] if limit is not None else body


def multipart_body(
    fields: list[tuple[str, str]],
    file_path: Path,
    *,
    file_field: str = "file",
    file_content_type: str = "audio/wav",
) -> tuple[bytes, str]:
    """multipart 表单（文件 + 文本字段）→ (请求体, Content-Type)。

    转写/合成类端点的请求体。文件名里的双引号剥掉——它是 boundary 之外
    唯一能让 form-data 头提前闭合的字符。"""
    boundary = f"----DramaClip{time.time_ns():x}"
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode()
        )
    filename = file_path.name.replace('"', "")
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\nContent-Type: {file_content_type}\r\n\r\n'
        ).encode()
    )
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
