"""音色能力口径：参考音色（可克隆）与模型固定音色的解析与预检。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.tts import voice_capability, voice_chain


def _profile(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "vp_1",
        "name": "林晚",
        "engine": "audiocpp",
        "kind": "reference",
        "payload": "voices/vp_1/seed.wav",
        "fingerprint": "a" * 64,
        "lang": "zh",
        "archived_at": None,
    }
    base.update(extra)
    return base


def _install(data_dir: Path, family: str) -> None:
    folder = data_dir / "models" / "tts" / "audiocpp" / family
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model.gguf").write_bytes(b"gguf")


def test_reference_card_rejected_on_non_clone_engine() -> None:
    issue = voice_capability.profile_issue(_profile(engine="edge"), engine="edge")
    assert "参考音色（可克隆）" in issue
    assert "本地克隆模型" in issue


def test_reference_card_needs_installed_clone_model(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    issue = voice_capability.profile_issue(_profile(), engine="audiocpp", data_dir=data_dir)
    assert "还没安装可克隆的配音模型" in issue
    _install(data_dir, "index_tts2")
    assert voice_capability.profile_issue(_profile(), engine="audiocpp", data_dir=data_dir) == ""


def test_fixed_kokoro_preset_needs_kokoro_model(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    preset = _profile(kind="preset.local", payload="zf_xiaobei")
    issue = voice_capability.profile_issue(preset, engine="audiocpp", data_dir=data_dir)
    assert "Kokoro" in issue
    _install(data_dir, "kokoro_tts")
    assert voice_capability.profile_issue(preset, engine="audiocpp", data_dir=data_dir) == ""


def test_voice_chain_surfaces_capability_issue(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with pytest.raises(voice_chain.VoiceUnavailable, match="还没安装可克隆"):
        voice_chain.resolve(
            engine="audiocpp",
            settings={},
            profile=_profile(),
            data_dir=data_dir,
        )
    _install(data_dir, "index_tts2")
    choice = voice_chain.resolve(
        engine="audiocpp",
        settings={},
        profile=_profile(),
        data_dir=data_dir,
    )
    assert choice.voice == "voices/vp_1/seed.wav"
