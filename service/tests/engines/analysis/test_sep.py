"""engines.analysis.sep：转写前人声分离的开关、复用与回退。

这一层的全部意义是「不挡住转写」：所以每条失败路径都必须有用例，且断言的是
「返回原音轨 + 一句原因」，不是「抛错」。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines.analysis import runtime, sep
from dramaclip.engines.tts import vocal_separation


@pytest.fixture()
def wav(tmp_path: Path) -> Path:
    path = tmp_path / "ep1.wav"
    path.write_bytes(b"RIFF")
    return path


def test_disabled_returns_source_without_touching_the_runtime(
    wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_a: object, **_k: object) -> object:
        raise AssertionError("开关关着就不该碰分离运行时")

    monkeypatch.setattr(vocal_separation, "clean_reference", _boom)
    result = sep.asr_input(wav, enabled=False)
    assert result.path == wav
    assert result.note is None
    assert result.reused is False


def test_success_returns_cleaned_track(
    wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cleaned = wav.with_name(wav.stem + ".cleaned.wav")
    cleaned.write_bytes(b"RIFF")

    def _fake(_models: Path, src: Path, *, device: str = "auto") -> object:
        assert src == wav
        assert device == "auto"
        return SimpleNamespace(path=cleaned)

    monkeypatch.setattr(vocal_separation, "clean_reference", _fake)
    result = sep.asr_input(wav, enabled=True)
    assert result.path == cleaned
    assert result.note is None


def test_runtime_error_falls_back_with_a_reason(
    wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tts-venv 缺失/模型下载失败/超时都走这条路：回退，但要说破。"""

    def _broken(_models: Path, _src: Path, *, device: str = "auto") -> object:
        raise RuntimeError("人声分离需要 tts-venv（未安装）")

    monkeypatch.setattr(vocal_separation, "clean_reference", _broken)
    result = sep.asr_input(wav, enabled=True)
    assert result.path == wav
    assert result.note is not None
    assert "tts-venv" in result.note
    assert "\n" not in result.note, "原因要压成一行，否则会撑破回执行"


def test_fresh_cleaned_track_is_reused(
    wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """干声比源新就复用：中断重跑不该再花一遍分离时间。"""
    cleaned = wav.with_name(wav.stem + ".cleaned.wav")
    cleaned.write_bytes(b"RIFF")
    later = time.time() + 10
    os.utime(cleaned, (later, later))

    def _boom(*_a: object, **_k: object) -> object:
        raise AssertionError("已有新鲜干声就不该再跑一次")

    monkeypatch.setattr(vocal_separation, "clean_reference", _boom)
    result = sep.asr_input(wav, enabled=True)
    assert result.path == cleaned
    assert result.reused is True


def test_stale_cleaned_track_is_recomputed(
    wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """源比干声新（重抽过音频）→ 旧干声作废。"""
    cleaned = wav.with_name(wav.stem + ".cleaned.wav")
    cleaned.write_bytes(b"RIFF")
    newer = time.time() + 10
    os.utime(wav, (newer, newer))
    called: list[Path] = []

    def _fake(_models: Path, src: Path, *, device: str = "auto") -> object:
        called.append(src)
        return SimpleNamespace(path=cleaned)

    monkeypatch.setattr(vocal_separation, "clean_reference", _fake)
    sep.asr_input(wav, enabled=True)
    assert called == [wav]

def test_switch_defaults_off_and_project_overrides_global() -> None:
    """默认关；项目开了就开，项目说了「关」也算数（空值才回落全局）。"""
    assert runtime.separate_vocals({}) is False
    assert runtime.separate_vocals({"asr.separate_vocals": "1"}) is True
    assert runtime.separate_vocals({}, {"asr.separate_vocals": "1"}) is True
    assert runtime.separate_vocals(
        {"asr.separate_vocals": "1"}, {"asr.separate_vocals": "0"}
    ) is False, "项目级覆盖全局：一部干净对白的剧不该被迫剥人声"
    assert runtime.separate_vocals(
        {"asr.separate_vocals": "1"}, {"asr.separate_vocals": ""}
    ) is True, "空值=没意见，回落全局"
