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
    return synthesis._EnginePool("indextts2", None, None)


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
        "tts.voice.indextts2": main,
        "tts.voice.indextts2.a": a,
        "tts.voice.indextts2.b": b,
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
    settings = {"tts.voice.indextts2": main}
    pool = _pool(monkeypatch)
    items = [
        NarrationText(id="x", voice="zh-CN-YunxiNeural"),
        NarrationText(id="y", voice="zh-CN-XiaoyiNeural"),
    ]

    assert pool.voice_for_item(items[0], settings) == main
    assert pool.voice_for_item(items[1], settings) == main
    assert pool.voice_pairs_unconfigured(items, settings) is True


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
