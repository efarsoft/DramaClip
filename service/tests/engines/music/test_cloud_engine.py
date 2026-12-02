"""Fun-Music 云端引擎的纯函数边界：地址补全与音频字段兼容。"""

from __future__ import annotations

from dramaclip.engines.music.cloud import FunMusicEngine, resolve_endpoint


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
