"""TTS 缓存身份单一真相源：试听、长文工具、narration 导出共用。"""

from __future__ import annotations

import hashlib

from dramaclip.api import tools as tools_api
from dramaclip.api import tts as tts_api
from dramaclip.engines.narration import synthesis
from dramaclip.engines.tts import cache_identity


def test_default_local_auto_keeps_legacy_preview_keys_but_narration_carries_format_rev() -> None:
    """试听/长文工具键逐字节兼容；旁白键带落盘格式版本。

    2026-12-10 换了配音落盘编码（32kbps mp3 / PCM 冒充 .mp3 → 统一 96kbps mp3）：
    同一个句子在旧键下永远是旧音质，必须换代。试听与工具链不产成片，保持历史键。
    """
    assert cache_identity.service_identity() == ""
    assert cache_identity.preview_key("edge", "v", "t", "auto", "") == (
        "preview-edge-" + hashlib.sha1(b"edge|v|t|auto|||").hexdigest()[:12]
    )
    assert cache_identity.tools_key("edge", "v", "t", "auto", "") == (
        "tools-tts-edge-" + hashlib.sha1(b"edge|v|t|auto|||").hexdigest()[:12]
    )
    assert cache_identity.narration_cache_key("t", "edge", "v", "1.1", "") == (
        hashlib.sha256(
            f"t|edge|v|1.1|fmt={cache_identity._AUDIO_FORMAT_REV}".encode()
        ).hexdigest()
    )


def test_identity_changes_with_every_output_affecting_field() -> None:
    base = cache_identity.service_identity("sk-secret", "model-a", "https://a/v1", "cpu")
    assert len(base) == 64
    assert "sk-secret" not in base
    assert cache_identity.service_identity("sk-other", "model-a", "https://a/v1", "cpu") != base
    assert cache_identity.service_identity("sk-secret", "model-b", "https://a/v1", "cpu") != base
    assert cache_identity.service_identity("sk-secret", "model-a", "https://b/v1", "cpu") != base
    assert cache_identity.service_identity("sk-secret", "model-a", "https://a/v1", "cuda") != base
    assert cache_identity.service_identity("", "", "", "cpu") != cache_identity.service_identity(
        "", "", "", "cuda"
    )


def test_three_entrypoints_delegate_to_the_same_identity_rules() -> None:
    identity = cache_identity.service_identity("sk", "m", "https://a/v1", "cpu")
    assert synthesis._engine_identity("sk", "m", "https://a/v1", "cpu") == identity
    assert tts_api._content_key("openai_compat", "v", "t", "cpu", "m", "sk", "https://a/v1") == (
        cache_identity.preview_key("openai_compat", "v", "t", "cpu", "m", "sk", "https://a/v1")
    )
    assert tools_api._content_key("openai_compat", "v", "t", "cpu", "m", "sk", "https://a/v1") == (
        cache_identity.tools_key("openai_compat", "v", "t", "cpu", "m", "sk", "https://a/v1")
    )


def test_profile_tag_sits_before_format_and_empty_keeps_legacy_key() -> None:
    """音色卡身份插在 fmt 之前；没绑卡时键逐字节不变（存量音频不白重合成）。

    绑定后必须换新命名空间：同一句、同一个 voice 值，换了一张卡就是另一把嗓子。
    """
    legacy = cache_identity.narration_cache_key("t", "edge", "v", "1.1")
    assert cache_identity.narration_cache_key("t", "edge", "v", "1.1", profile="") == legacy
    bound = cache_identity.narration_cache_key("t", "edge", "v", "1.1", profile="vp_1@ab")
    assert bound == hashlib.sha256(
        f"t|edge|v|1.1|profile=vp_1@ab|fmt={cache_identity._AUDIO_FORMAT_REV}".encode()
    ).hexdigest()
    assert bound != legacy
    # 试听键同一口径：绑卡前逐字节兼容，绑卡后换命名空间
    assert cache_identity.preview_key("edge", "v", "t", "auto", "") == (
        "preview-edge-" + hashlib.sha1(b"edge|v|t|auto|||").hexdigest()[:12]
    )
    assert cache_identity.preview_key("edge", "v", "t", "auto", "", profile="vp_1@ab") == (
        "preview-edge-" + hashlib.sha1(b"edge|v|t|auto||||profile=vp_1@ab").hexdigest()[:12]
    )


def test_sensitive_values_never_appear_in_cache_filenames() -> None:
    secret = "sk-super-secret"
    identity = cache_identity.service_identity(secret, "model", "https://endpoint", "cpu")
    preview = cache_identity.preview_key("openai_compat", "v", "t", "cpu", "model", secret, "https://endpoint")
    tools = cache_identity.tools_key("openai_compat", "v", "t", "cpu", "model", secret, "https://endpoint")
    narration = cache_identity.narration_cache_key("t", "openai_compat", "v", "1.1", identity)
    assert secret not in preview + tools + narration + identity
    assert "https://endpoint" not in preview + tools + narration + identity
