"""Fun-Music 云端引擎的纯函数边界：地址补全与音频字段兼容。"""

from __future__ import annotations

import base64
import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.music.cloud import FunMusicEngine, resolve_endpoint
from dramaclip.engines.music.generator import GenerateRequest


def test_resolve_endpoint_accepts_workspace_base_v1_or_full_url() -> None:
    assert resolve_endpoint("") == (
        "https://dashscope.aliyuncs.com/api/v1/services/audio/music/generation"
    )
    assert resolve_endpoint("https://ws.cn-beijing.maas.aliyuncs.com") == (
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/music/generation"
    )
    assert resolve_endpoint("https://ws.cn-beijing.maas.aliyuncs.com/api/v1") == (
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/music/generation"
    )
    full = "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/music/generation"
    assert resolve_endpoint(full) == full


def test_audio_of_accepts_output_audio_and_nested_output() -> None:
    url = {"url": "https://example.com/a.mp3"}
    assert FunMusicEngine._audio_of({"output": {"audio": url}}) == url
    assert FunMusicEngine._audio_of({"output": {"output": {"audio": url}}}) == url
    assert FunMusicEngine._audio_of({"output": {}}) is None


def test_available_requires_key() -> None:
    assert FunMusicEngine("").is_available()[0] is False
    assert FunMusicEngine("sk-test").is_available() == (True, "云端模型就绪")


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/private/music.mp3",
        "ftp://example.com/api/v1",
        "https://user:password@example.com/api/v1",
        "not-a-url",
    ],
)
def test_resolve_endpoint_rejects_non_http_or_embedded_credentials(url: str) -> None:
    with pytest.raises(ValueError):
        resolve_endpoint(url)


class _Resp:
    def __init__(self, body: bytes) -> None:
        self._stream = io.BytesIO(body)

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *_args: object) -> None:
        self._stream.close()

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)


def _request() -> GenerateRequest:
    return GenerateRequest(
        caption="warm strings and soft piano",
        lyrics="secret lyrics must not leave this machine",
        duration_s=120,
        bpm=90,
        emotion="default",
    )


def test_cloud_music_sends_only_style_prompt_and_instrumental_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """数据边界：云端只接收风格描述与纯器乐开关，不接收歌词、时长或剧集信息。"""
    audio = b"ID3fake-audio"
    payload = {"output": {"audio": {"data": base64.b64encode(audio).decode("ascii")}}}
    captured: list[Any] = []

    def fake_urlopen(request: Any, timeout: float) -> _Resp:
        captured.append(request)
        return _Resp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = FunMusicEngine(
        api_key="sk-test", model="fun-music-v1", base_url="https://music.example.com/api/v1"
    ).synthesize(_request(), tmp_path)

    request = captured[0]
    body = json.loads(request.data.decode("utf-8"))
    assert request.full_url == "https://music.example.com/api/v1/services/audio/music/generation"
    assert request.headers["Authorization"] == "Bearer sk-test"
    assert body == {
        "model": "fun-music-v1",
        "input": {
            "prompt": "warm strings and soft piano",
            "is_instrumental": True,
        },
        "format": "mp3",
    }
    assert "secret lyrics" not in request.data.decode("utf-8")
    assert "sk-test" not in request.data.decode("utf-8")
    assert out.read_bytes() == audio


def test_audio_download_rejects_local_file_scheme(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = False

    def fake_urlopen(*_args: Any, **_kwargs: Any) -> _Resp:
        nonlocal called
        called = True
        return _Resp(b"audio")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    dest = tmp_path / "a.mp3"
    with pytest.raises(ValueError, match="http:// 或 https://"):
        FunMusicEngine._download("file:///C:/private/a.mp3", dest)
    assert called is False
    assert not dest.exists()


def test_audio_download_enforces_size_limit_and_cleans_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dramaclip.engines.music.cloud._MAX_AUDIO_BYTES", 8)
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_kw: _Resp(b"123456789"))
    dest = tmp_path / "a.mp3"
    with pytest.raises(RuntimeError, match="大小上限"):
        FunMusicEngine._download("https://example.com/a.mp3", dest)
    assert not dest.exists()


def test_cloud_music_http_error_redacts_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = urllib.error.HTTPError(
        "https://music.example.com/api/v1/services/audio/music/generation",
        401,
        "Unauthorized",
        {},
        io.BytesIO(b'{"error":"bad token sk-test"}'),
    )

    def fake_urlopen(*_args: Any, **_kwargs: Any) -> _Resp:
        raise error

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as caught:
        FunMusicEngine(api_key="sk-test").synthesize(_request(), tmp_path)
    assert "sk-test" not in str(caught.value)
    assert "[REDACTED]" in str(caught.value)
