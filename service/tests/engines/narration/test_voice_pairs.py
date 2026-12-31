"""S6 双人音色：克隆引擎下 A/B 各读一条参考音，没配就回落并留痕。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.narration import synthesis
from dramaclip.engines.narration.models import NarrationText


class _DummyEngine:
    def capabilities(self):
        return type("Cap", (), {"supports_emotion": False})()

    def synthesize(self, *a, **k):  # pragma: no cover - 本用例不真合成
        raise AssertionError("不该走到合成")


def _pool(monkeypatch: pytest.MonkeyPatch) -> synthesis._EnginePool:
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: _DummyEngine())
    return synthesis._EnginePool("audiocpp", None, None)


def _ref(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.write_bytes(b"RIFF")
    return str(path)


def test_dual_roles_read_their_own_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A/B 各配一条参考音：两个人的声音，才叫对谈。"""
    main = _ref(tmp_path, "main.wav")
    a = _ref(tmp_path, "a.wav")
    b = _ref(tmp_path, "b.wav")
    settings = {
        "tts.voice.audiocpp": main,
        "tts.voice.audiocpp.a": a,
        "tts.voice.audiocpp.b": b,
    }
    pool = _pool(monkeypatch)

    assert pool.voice_for_item(NarrationText(id="x", voice="zh-CN-YunxiNeural"), settings) == a
    assert pool.voice_for_item(NarrationText(id="y", voice="zh-CN-XiaoyiNeural"), settings) == b
    assert not pool.voice_pairs_unconfigured(
        [
            NarrationText(id="x", voice="zh-CN-YunxiNeural"),
            NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
        ],
        settings,
    )


def test_missing_pair_falls_back_to_the_main_reference_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只配了主参考音：两人同色可以出片，但必须留一条能看见的痕。"""
    main = _ref(tmp_path, "main.wav")
    settings = {"tts.voice.audiocpp": main}
    pool = _pool(monkeypatch)
    items = [
        NarrationText(id="x", voice="zh-CN-YunxiNeural"),
        NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
    ]

    assert pool.voice_for_item(items[0], settings) == main
    assert pool.voice_for_item(items[1], settings) == main
    assert pool.voice_pairs_unconfigured(items, settings) is True


def test_explicit_ab_slots_using_same_reference_are_still_a_conflict(
    tmp_path: Path,
) -> None:
    same = _ref(tmp_path, "same.wav")
    settings = {
        "tts.voice.audiocpp.a": same,
        "tts.voice.audiocpp.b": same,
    }
    items = [
        NarrationText(id="x", voice="zh-CN-YunxiNeural"),
        NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
    ]

    warning = synthesis.dual_voice_conflict_warning(
        items, settings, engine="audiocpp"
    )

    assert warning is not None
    assert "同一条参考音" in warning


def test_distinct_ab_references_have_no_conflict(tmp_path: Path) -> None:
    a = _ref(tmp_path, "a.wav")
    b = _ref(tmp_path, "b.wav")
    settings = {
        "tts.voice.audiocpp.a": a,
        "tts.voice.audiocpp.b": b,
    }
    items = [
        NarrationText(id="x", voice="zh-CN-YunxiNeural"),
        NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
    ]

    assert (
        synthesis.dual_voice_conflict_warning(items, settings, engine="audiocpp")
        is None
    )


def test_edge_engine_does_not_apply_local_ab_reference_check(tmp_path: Path) -> None:
    items = [
        NarrationText(id="x", voice="zh-CN-YunxiNeural"),
        NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
    ]

    assert (
        synthesis.dual_voice_conflict_warning(
            items, {}, engine="edge", default_voice="zh-CN-XiaoxiaoNeural"
        )
        is None
    )


def test_edge_engine_keeps_its_own_voice_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非克隆引擎的音色名照旧生效：别把 A/B 的名字改没了。"""
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: _DummyEngine())
    pool = synthesis._EnginePool("edge", None, None)
    settings = {"tts.voice.edge": "zh-CN-XiaoxiaoNeural"}

    assert (
        pool.voice_for_item(NarrationText(id="x", voice="zh-CN-YunxiNeural"), settings)
        == "zh-CN-YunxiNeural"
    )
    assert pool.voice_pairs_unconfigured([], settings) is False


def _cloud_pool(monkeypatch: pytest.MonkeyPatch, engine: str = "cosyvoice_cloud"):
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: _DummyEngine())
    return synthesis._EnginePool(engine, None, None, model="cosyvoice-v3-flash")


def _dual_items() -> list[NarrationText]:
    return [
        NarrationText(id="a1", voice="zh-CN-YunxiNeural"),
        NarrationText(id="b1", voice="zh-CN-XiaoyiNeural"),
    ]


def test_cloud_dual_roles_use_model_default_pair(monkeypatch: pytest.MonkeyPatch) -> None:
    """云端已知模型无需参考音频：A/B 自动落到同代际的男女两个系统音色。"""
    pool = _cloud_pool(monkeypatch)
    settings = {
        "tts.model": "cosyvoice-v3-flash",
        "tts.voice.cosyvoice_cloud": "longanyang",
    }

    assert pool.voice_for_item(_dual_items()[0], settings) == "longanyang"
    assert pool.voice_for_item(_dual_items()[1], settings) == "longanhuan_v3"
    assert pool.dual_voice_warning(_dual_items(), settings) is None


def test_cloud_dual_explicit_ab_slots_override_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _cloud_pool(monkeypatch)
    settings = {
        "tts.model": "cosyvoice-v3-flash",
        "tts.voice.cosyvoice_cloud.a": "longtian_v3",
        "tts.voice.cosyvoice_cloud.b": "longanrou_v3",
    }

    assert pool.voice_for_item(_dual_items()[0], settings) == "longtian_v3"
    assert pool.voice_for_item(_dual_items()[1], settings) == "longanrou_v3"


def test_cloud_dual_same_explicit_voice_is_a_conflict() -> None:
    settings = {
        "tts.model": "cosyvoice-v3-flash",
        "tts.voice.cosyvoice_cloud.a": "longanyang",
        "tts.voice.cosyvoice_cloud.b": "longanyang",
    }

    warning = synthesis.dual_voice_conflict_warning(
        _dual_items(), settings, engine="cosyvoice_cloud"
    )

    assert warning is not None
    assert "同一个云端音色" in warning


def test_unknown_cloud_model_without_pair_warns_about_shared_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _cloud_pool(monkeypatch)
    settings = {
        "tts.model": "my-custom-tts",
        "tts.voice.cosyvoice_cloud": "my-cloned-voice",
    }

    assert pool.voice_for_item(_dual_items()[0], settings) == "my-cloned-voice"
    assert pool.voice_for_item(_dual_items()[1], settings) == "my-cloned-voice"
    assert pool.dual_voice_warning(_dual_items(), settings) is not None


def test_known_model_custom_main_is_not_replaced_by_default_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _cloud_pool(monkeypatch)
    settings = {
        "tts.model": "cosyvoice-v3-flash",
        "tts.voice.cosyvoice_cloud": "my-cloned-narrator",
    }

    assert pool.voice_for_item(_dual_items()[0], settings) == "my-cloned-narrator"
    assert pool.voice_for_item(_dual_items()[1], settings) == "my-cloned-narrator"
    assert pool.dual_voice_warning(_dual_items(), settings) is not None


def test_openai_compatible_dual_slots_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = _cloud_pool(monkeypatch, engine="openai_compat")
    settings = {
        "tts.voice.openai_compat.a": "model:alex",
        "tts.voice.openai_compat.b": "model:anna",
    }

    assert pool.voice_for_item(_dual_items()[0], settings) == "model:alex"
    assert pool.voice_for_item(_dual_items()[1], settings) == "model:anna"
    assert pool.dual_voice_warning(_dual_items(), settings) is None
