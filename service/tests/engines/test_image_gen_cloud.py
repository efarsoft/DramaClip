"""engines.image_gen.cloud：OpenAI 兼容图片接口的请求形状、响应解析与错误擦除。"""

from __future__ import annotations

import base64
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.image_gen import cloud

_PNG = b"\x89PNG\r\n\x1a\n fake png"


class _Resp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def read(self) -> bytes:
        return self._data


def test_images_endpoint_strips_known_suffixes() -> None:
    assert cloud.images_endpoint("https://api.example.com/v1", "generations") == (
        "https://api.example.com/v1/images/generations"
    )
    assert cloud.images_endpoint(
        "https://api.example.com/v1/images/generations", "edits"
    ) == "https://api.example.com/v1/images/edits"
    assert cloud.images_endpoint(
        "https://api.example.com/v1/images/edits/", "edits"
    ) == "https://api.example.com/v1/images/edits"
    assert cloud.images_endpoint(
        "https://api.example.com/v1/chat/completions", "generations"
    ) == "https://api.example.com/v1/images/generations"


def test_generate_image_posts_json_and_decodes_b64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["auth"] = request.headers.get("Authorization")
        captured["content_type"] = request.headers.get("Content-type")
        payload = {"data": [{"b64_json": base64.b64encode(_PNG).decode("ascii")}]}
        return _Resp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    images = cloud.generate_image(
        base_url="https://api.example.com/v1",
        api_key="sk-img-secret",
        model="gpt-image-1",
        prompt="画一张竖屏封面",
        size="1024x1536",
    )

    assert images == [_PNG]
    assert captured["url"] == "https://api.example.com/v1/images/generations"
    assert captured["auth"] == "Bearer sk-img-secret"
    assert captured["content_type"] == "application/json"
    assert captured["body"]["model"] == "gpt-image-1"
    assert captured["body"]["prompt"] == "画一张竖屏封面"
    assert captured["body"]["size"] == "1024x1536"
    assert captured["body"]["n"] == 1
    assert captured["body"]["response_format"] == "b64_json"


def test_edit_image_posts_multipart_with_reference_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = tmp_path / "frame.png"
    frame.write_bytes(_PNG)
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        captured["url"] = request.full_url
        captured["body"] = request.data
        captured["content_type"] = request.headers.get("Content-type")
        captured["auth"] = request.headers.get("Authorization")
        payload = {"output": {"results": [{"b64_json": base64.b64encode(_PNG).decode()}]}}
        return _Resp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    images = cloud.edit_image(
        base_url="https://api.example.com/v1/images/edits",
        api_key="sk-img-secret",
        model="gpt-image-1",
        image_path=frame,
        prompt="remove subtitles",
    )

    assert images == [_PNG]
    assert captured["url"] == "https://api.example.com/v1/images/edits"
    assert captured["auth"] == "Bearer sk-img-secret"
    assert str(captured["content_type"]).startswith("multipart/form-data; boundary=")
    body = captured["body"]
    assert b'name="model"' in body and b"gpt-image-1" in body
    assert b'name="prompt"' in body and b"remove subtitles" in body
    assert b'name="response_format"' in body and b"b64_json" in body
    assert b'name="image"; filename="frame.png"' in body
    assert _PNG in body


def test_generate_image_downloads_url_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        url = request.full_url
        calls.append(url)
        if url.endswith("/images/generations"):
            payload = {"data": [{"url": "http://cdn.example.com/out.png"}]}
            return _Resp(json.dumps(payload).encode("utf-8"))
        return _Resp(_PNG)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    images = cloud.generate_image(
        base_url="https://api.example.com/v1",
        api_key="sk-img-secret",
        model="flux-1",
        prompt="cover",
    )

    assert images == [_PNG]
    assert calls == [
        "https://api.example.com/v1/images/generations",
        "http://cdn.example.com/out.png",
    ]


def test_http_error_redacts_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    key = "sk-super-secret-key"

    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            hdrs=None,  # type: ignore[arg-type]
            fp=__import__("io").BytesIO(f"bad key {key}".encode()),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(cloud.ImageGenError) as excinfo:
        cloud.generate_image(
            base_url="https://api.example.com/v1",
            api_key=key,
            model="gpt-image-1",
            prompt="x",
        )

    message = str(excinfo.value)
    assert "HTTP 401" in message
    assert key not in message
    assert "[REDACTED]" in message


def test_error_payload_raises_readable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        payload = {"error": {"message": "model not found"}}
        return _Resp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(cloud.ImageGenError, match="model not found"):
        cloud.generate_image(
            base_url="https://api.example.com/v1",
            api_key="sk-img-secret",
            model="missing",
            prompt="x",
        )


def test_missing_fields_and_missing_frame_raise(tmp_path: Path) -> None:
    with pytest.raises(cloud.ImageGenError, match="base_url"):
        cloud.generate_image(
            base_url=" ", api_key="k", model="m", prompt="p"
        )
    with pytest.raises(cloud.ImageGenError, match="参考帧不存在"):
        cloud.edit_image(
            base_url="https://api.example.com/v1",
            api_key="k",
            model="m",
            image_path=tmp_path / "missing.png",
            prompt="p",
        )
