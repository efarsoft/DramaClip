"""云端 TTS 音色与模型代际、旧全局设置之间的隔离规则。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dramaclip.engines.narration.synthesis import _EnginePool
from dramaclip.engines.tts import cloud_voices, voice_chain


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("cosyvoice-v2", "longxiaochun_v2"),
        ("cosyvoice-v3-flash", "longanyang"),
        ("qwen-audio-3.0-tts-flash", "longanhuan_v3.6"),
        ("qwen-audio-3.1-tts-flash", "longanhuan_v3.1"),
        ("qwen3-tts-flash", "Cherry"),
        # v3.5 不提供系统音色：不能再伪造一个 long* 默认值。
        ("cosyvoice-v3.5-flash", ""),
    ],
)
def test_default_voice_matches_model_generation(model: str, expected: str) -> None:
    assert cloud_voices.default_cloud_voice(model) == expected


def test_legacy_local_voice_does_not_leak_to_bailian() -> None:
    settings = {
        "tts.voice": "zf_003",
        "tts.model": "cosyvoice-v3-flash",
    }

    choice = voice_chain.resolve(engine="cosyvoice_cloud", settings=settings)

    assert choice.voice == ""
    assert choice.source == "none"


def test_legacy_edge_voice_does_not_leak_to_bailian() -> None:
    choice = voice_chain.resolve(
        engine="cosyvoice_cloud",
        settings={"tts.voice": "zh-CN-XiaoxiaoNeural"},
    )

    assert choice.voice == ""


def test_legacy_cloud_voice_still_inherits_when_generation_matches() -> None:
    choice = voice_chain.resolve(
        engine="cosyvoice_cloud",
        settings={
            "tts.voice": "longanyang",
            "tts.model": "cosyvoice-v3-flash",
        },
    )

    assert (choice.voice, choice.source) == ("longanyang", "legacy")


def test_legacy_qwen_30_voice_does_not_leak_to_qwen_31_model() -> None:
    choice = voice_chain.resolve(
        engine="cosyvoice_cloud",
        settings={
            "tts.voice": "longanhuan_v3.6",
            "tts.model": "qwen-audio-3.1-tts-flash",
        },
    )

    assert choice.voice == ""


def test_engine_specific_voice_is_explicit_and_not_guessed() -> None:
    """引擎键是用户在云端卡片显式选择的值；即使像旧 ID 也保留，由服务商给准确错误。"""
    choice = voice_chain.resolve(
        engine="cosyvoice_cloud",
        settings={
            "tts.voice.cosyvoice_cloud": "zf_003",
            "tts.voice": "longanyang",
        },
    )

    assert (choice.voice, choice.source) == ("zf_003", "engine_key")


def test_segment_wrong_voice_generation_falls_back_to_engine_default() -> None:
    pool = object.__new__(_EnginePool)
    pool._requested = "cosyvoice_cloud"
    pool._setting = "cosyvoice_cloud"
    pool._profile = None
    pool._data_dir = None
    old_item = SimpleNamespace(voice="longanhuan_v3.6")
    matching_item = SimpleNamespace(voice="longanhuan_v3.1")
    settings = {"tts.model": "qwen-audio-3.1-tts-flash"}

    assert pool.voice_for_item(old_item, settings) == ""
    assert pool.voice_for_item(matching_item, settings) == "longanhuan_v3.1"


def test_engine_pool_uses_voice_chain_for_legacy_fallback() -> None:
    pool = object.__new__(_EnginePool)
    pool._profile = None
    pool._setting = "cosyvoice_cloud"
    pool._data_dir = None

    assert pool.voice_for({"tts.voice": "zf_003"}) == ""


def test_segment_edge_voice_is_rejected_for_cloud_pool_fallback() -> None:
    pool = object.__new__(_EnginePool)
    pool._requested = "cosyvoice_cloud"
    pool._profile = None
    pool._setting = "cosyvoice_cloud"
    pool._data_dir = None
    item = SimpleNamespace(voice="zh-CN-XiaoxiaoNeural")

    assert pool.voice_for_item(item, {"tts.voice": "zf_003"}) == ""


@pytest.mark.parametrize(
    ("model", "current", "expected"),
    [
        # 本地/Edge 旧值换成当前模型默认值。
        ("cosyvoice-v3-flash", "zf_003", "longanyang"),
        ("qwen-audio-3.1-tts-flash", "longanhuan_v3.6", "longanhuan_v3.1"),
        ("qwen3-tts-flash", "longanhuan_v3.1", "Cherry"),
        ("qwen-audio-3.1-tts-flash", "Cherry", "longanhuan_v3.1"),
        # v3.5 已知系统音色必须清空，提示填复刻/设计 ID；用户自定义音色保留。
        ("cosyvoice-v3.5-flash", "longanyang", ""),
        (
            "cosyvoice-v3.5-flash",
            "cosyvoice-v3.5-flash-vc-custom-id",
            "cosyvoice-v3.5-flash-vc-custom-id",
        ),
        # 不认识的克隆 ID 不擅自替换。
        ("cosyvoice-v3-flash", "my-cloned-voice-id", "my-cloned-voice-id"),
    ],
)
def test_reconcile_cloud_voice(model: str, current: str, expected: str) -> None:
    assert cloud_voices.reconcile_voice(model, current) == expected
