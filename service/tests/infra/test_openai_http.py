"""OpenAI 兼容传输原语：端点归一、请求体装配、错误体脱敏、multipart。

这些函数是各引擎共用的底座，行为必须逐条钉死——一旦某处悄悄改口径（比如
ensure_ascii 翻回 True），八个调用点同时中招却各自只表现出「偶发 550」，比
直接在这里断言更难查。
"""

from __future__ import annotations

import io
import urllib.error
from pathlib import Path

from dramaclip.infra.openai_http import (
    REDACTED,
    auth_headers,
    chat_endpoint,
    json_body,
    mask_key,
    multipart_body,
    read_error_body,
)

# ---- chat_endpoint：四种填法都要落到能用的完整端点 ----

def test_chat_endpoint_does_not_invent_v1_for_bare_host() -> None:
    """base_url 由用户填到含版本段；本函数不猜前缀，直接接路径（收口前原样口径）。"""
    assert chat_endpoint("http://127.0.0.1:8000") == "http://127.0.0.1:8000/chat/completions"


def test_chat_endpoint_keeps_versioned_base() -> None:
    assert chat_endpoint("https://x/v1") == "https://x/v1/chat/completions"
    assert chat_endpoint("https://dashscope.aliyuncs.com/compatible-mode/v1") == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    )
    # 百炼业务空间专属域名（推荐入口）与旧域名同构，直接按 /compatible-mode/v1 拼
    assert chat_endpoint(
        "https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    ) == (
        "https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
    )


def test_chat_endpoint_passthrough_full_url() -> None:
    url = "https://gw.example.com/api/v1/chat/completions"
    assert chat_endpoint(url) == url


def test_chat_endpoint_trims_trailing_slash_and_spaces() -> None:
    assert chat_endpoint("  https://x/v1/  ") == "https://x/v1/chat/completions"


def test_chat_endpoint_custom_gateway_prefix_left_intact() -> None:
    """带其它路径前缀、又不以版本段结尾的：直接接 /chat/completions，不猜 /v1。"""
    assert chat_endpoint("https://gw.example.com/openai-ish") == (
        "https://gw.example.com/openai-ish/chat/completions"
    )


# ---- json_body：中文去转义是硬约束（实测转义体积触发网关 550）----

def test_json_body_keeps_cjk_unescaped() -> None:
    body = json_body({"text": "解说"})
    assert body == '{"text": "解说"}'.encode()
    assert b"\\u" not in body


# ---- auth_headers ----

def test_auth_headers_omits_authorization_when_key_empty() -> None:
    assert "Authorization" not in auth_headers("")


def test_auth_headers_bearer_and_extras() -> None:
    headers = auth_headers(
        "sk-1", content_type="multipart/form-data; boundary=b", accept="application/json"
    )
    assert headers == {
        "Content-Type": "multipart/form-data; boundary=b",
        "Accept": "application/json",
        "Authorization": "Bearer sk-1",
    }


# ---- mask_key：本密钥整串擦除，空值不动作 ----

def test_mask_key_replaces_full_key() -> None:
    assert mask_key("echo sk-secret-key", "sk-secret-key") == f"echo {REDACTED}"


def test_mask_key_noop_on_empty_inputs() -> None:
    assert mask_key("whatever", "") == "whatever"
    assert mask_key("", "sk-x") == ""


# ---- read_error_body：只读一次、缓存复用、按 limit 截断、读失败兜底 ----

def _http_error(body: bytes | None) -> urllib.error.HTTPError:
    exc = urllib.error.HTTPError(
        url="https://x/v1/chat/completions",
        code=429,
        msg="Too Many Requests",
        hdrs={},  # type: ignore[arg-type]
        fp=io.BytesIO(body) if body is not None else None,
    )
    return exc


def test_read_error_body_caches_so_second_read_is_safe() -> None:
    exc = _http_error(b"rate limited sk-leak")
    first = read_error_body(exc)
    second = read_error_body(exc)  # 流已耗尽，靠缓存返回同一份
    assert first == second == "rate limited sk-leak"


def test_read_error_body_respects_limit() -> None:
    exc = _http_error(b"0123456789")
    assert read_error_body(exc, limit=4) == "0123"


def test_read_error_body_falls_back_when_stream_unreadable() -> None:
    class _BoomFP:
        def read(self, *_a: object) -> bytes:
            raise OSError("stream gone")

    exc = _http_error(b"unused")
    exc.fp = _BoomFP()  # 真机：连接被重置时读错误体会抛 OSError，必须兜住不崩
    assert read_error_body(exc)  # 回退到 str(exc)，非空


# ---- multipart_body ----

def test_multipart_body_shape_and_boundary(tmp_path: Path) -> None:
    clip = tmp_path / "a.wav"
    clip.write_bytes(b"RIFFdata")
    body, content_type = multipart_body([("model", "whisper-1")], clip)
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1]
    assert b'name="model"\r\n\r\nwhisper-1\r\n' in body
    assert b'name="file"; filename="a.wav"' in body
    assert b"Content-Type: audio/wav" in body
    assert b"RIFFdata" in body
    assert body.endswith(f"\r\n--{boundary}--\r\n".encode())


def test_multipart_body_strips_quotes_from_filename() -> None:
    class _Named:
        """只暴露 multipart_body 用到的两个成员——Windows 造不出带引号的真文件名。"""

        name = 'ev"il.wav'

        def read_bytes(self) -> bytes:
            return b"x"

    body, _ = multipart_body([], _Named())  # type: ignore[arg-type]
    assert b'filename="evil.wav"' in body
    assert b'ev"il' not in body


def test_multipart_body_custom_field_and_content_type(tmp_path: Path) -> None:
    clip = tmp_path / "model.bin"
    clip.write_bytes(b"blob")
    body, _ = multipart_body(
        [], clip, file_field="weights", file_content_type="application/octet-stream"
    )
    assert b'name="weights"; filename="model.bin"' in body
    assert b"Content-Type: application/octet-stream" in body
