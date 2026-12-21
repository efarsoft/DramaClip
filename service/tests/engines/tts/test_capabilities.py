"""A3：TTS 引擎能力声明——caps 值必须来自引擎真实属性（量出来的，不许编）。

重依赖全部 monkeypatch/临时目录假模型，绝不真加载。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.engines.tts import factory
from dramaclip.engines.tts.base import EngineCaps
from dramaclip.engines.tts.engines.edge import EdgeTtsEngine


def test_engine_caps_defaults_are_conservative() -> None:
    caps = EngineCaps()
    assert caps.supports_cloning is False
    assert caps.supports_emotion is False
    assert caps.speed_control == "none"
    assert caps.sample_rate == 0


# ---------------------------------------------------------------- edge


def test_edge_caps_reflect_the_cloud_service() -> None:
    caps = EdgeTtsEngine().capabilities()
    assert caps.sample_rate == 24000  # audio-24khz-48kbitrate-mono-mp3
    assert caps.supports_cloning is False
    assert caps.speed_control == "native"  # Communicate(rate=...) 实测存在


def test_edge_availability_reports_missing_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util

    real = importlib.util.find_spec

    def fake(name: str, *a: object, **k: object) -> object:
        return None if name == "edge_tts" else real(name)  # type: ignore[arg-type]

    monkeypatch.setattr(importlib.util, "find_spec", fake)
    ok, reason = EdgeTtsEngine().is_available()
    assert ok is False
    assert "edge-tts" in reason


def test_edge_availability_probes_the_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dramaclip.engines.tts.engines import edge as edge_mod

    monkeypatch.setattr(edge_mod, "_cloud_reachable", lambda: True)
    ok, reason = EdgeTtsEngine().is_available()
    assert ok is True
    assert "云端可达" in reason

    def boom() -> bool:
        raise OSError("连接超时")

    monkeypatch.setattr(edge_mod, "_cloud_reachable", boom)
    ok, reason = EdgeTtsEngine().is_available()
    assert ok is False
    assert "不可达" in reason and "连接超时" in reason


# ---------------------------------------------------------------- factory


def test_factory_capabilities_reaches_the_real_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.engines.tts.engines import edge as edge_mod

    monkeypatch.setattr(edge_mod, "_cloud_reachable", lambda: True)
    caps = factory.capabilities("edge", tmp_path)
    assert isinstance(caps, EngineCaps)
    assert caps.sample_rate == 24000
    assert caps.available is True


def test_factory_capabilities_catches_probe_explosions(tmp_path: Path) -> None:
    """单引擎探测抛异常不拖垮整体：异常进该条 reason，不向外抛。"""
    caps = factory.capabilities("audiocpp", tmp_path)
    assert caps.available is False
    assert caps.reason != ""
    # 未知引擎同样不抛
    unknown = factory.capabilities("vibevoice", tmp_path)
    assert unknown.available is False
    assert "vibevoice" in unknown.reason or "探测失败" in unknown.reason


def test_factory_capabilities_never_touches_supported_set() -> None:
    """registry.engine_ready 的防漂移判据读 factory.supported()：caps 接入不得动它。"""
    assert factory.supported() == frozenset(
        {
            "edge",
            "cosyvoice_cloud",
            "openai_compat",
            "audiocpp",
        }
    )
