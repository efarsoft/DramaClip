"""草稿配音：快引擎链、显式不回退、只做指定段。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import draft
from dramaclip.engines.narration.models import NarrationText, PlanData

SETTINGS: dict[str, str] = {
    "tts.voice.edge": "zh-CN-XiaoxiaoNeural",
    "tts.voice.audiocpp": "zf_xiaoxiao",
}


def _plan(*ids: str) -> PlanData:
    return PlanData(
        mode="dialogue_narration",
        narration_texts=[NarrationText(id=name, text=f"文案{name}") for name in ids],
    )


class _FakePool:
    """只实现草稿链用到的那两面：音色回退与逐段合成。"""

    def __init__(self, name: str, work_dir: Path) -> None:
        self.name = name
        self.work_dir = work_dir
        self.seen: list[str] = []

    def voice_for(self, settings: dict[str, str]) -> str:
        return settings.get(f"tts.voice.{self.name}") or settings.get("tts.voice") or ""

    def synthesize_item(
        self,
        item_id: str,
        text: str,
        voice: str,
        speed: str,
        work_dir: Path,
        cache_dir: Path,
        **_kwargs: Any,
    ) -> Path:
        self.seen.append(item_id)
        out = Path(work_dir) / f"{item_id}.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF")
        return out


@pytest.fixture()
def fake_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(draft.tts_base, "audio_duration_s", lambda _path: 1.75)


def test_auto_chain_skips_engines_that_cannot_be_built(
    tmp_path: Path, fake_audio: None
) -> None:
    built: list[str] = []

    def factory(name: str, *_args: Any, **_kwargs: Any) -> _FakePool:
        built.append(name)
        if name == "edge":
            raise RuntimeError("edge 不可用（无网络）")
        return _FakePool(name, tmp_path)

    result = draft.synthesize_draft_audio(
        _plan("n0"), SETTINGS, tmp_path, pool_factory=factory
    )
    assert built == ["edge", "audiocpp"]
    assert result["engine"] == "audiocpp"
    assert [item["narration_id"] for item in result["items"]] == ["n0"]
    assert result["items"][0]["duration_s"] == 1.75
    assert result["items"][0]["voice"] == "zf_xiaoxiao"


def test_explicit_draft_engine_never_falls_back(tmp_path: Path, fake_audio: None) -> None:
    def factory(name: str, *_args: Any, **_kwargs: Any) -> _FakePool:
        raise RuntimeError("模型未下载")

    with pytest.raises(RuntimeError, match="草稿引擎 audiocpp 不可用"):
        draft.synthesize_draft_audio(
            _plan("n0"),
            {**SETTINGS, draft.DRAFT_ENGINE_SETTING: "audiocpp"},
            tmp_path,
            pool_factory=factory,
        )


def test_chain_never_reaches_other_engines(tmp_path: Path, fake_audio: None) -> None:
    assert "cosyvoice_cloud" not in draft.DRAFT_CHAIN
    with pytest.raises(RuntimeError, match="快引擎全不可用"):
        draft.synthesize_draft_audio(
            _plan("n0"),
            SETTINGS,
            tmp_path,
            pool_factory=lambda *_a, **_k: _EmptyPool(),
        )


class _EmptyPool:
    def voice_for(self, _settings: dict[str, str]) -> str:
        return ""

    def synthesize_item(self, *_args: Any, **_kwargs: Any) -> Path:
        raise RuntimeError("合成失败")


def test_only_ids_limits_work(tmp_path: Path, fake_audio: None) -> None:
    pool = _FakePool("edge", tmp_path)
    result = draft.synthesize_draft_audio(
        _plan("n0", "n1", "n2"),
        SETTINGS,
        tmp_path,
        only_ids=["n1"],
        pool_factory=lambda *_a, **_k: pool,
    )
    assert pool.seen == ["n1"]
    assert [item["narration_id"] for item in result["items"]] == ["n1"]


def test_edge_voice_falls_back_when_slot_voice_is_a_reference_path(
    tmp_path: Path, fake_audio: None
) -> None:
    """克隆音色的参考音频路径喂给 edge 会直接炸：草稿链必须回落到引擎默认音色。"""
    plan = PlanData(
        mode="dialogue_narration",
        narration_texts=[
            NarrationText(id="n0", text="双人对谈", voice=r"D:\voices\ref.wav"),
            NarrationText(id="n1", text="双人对谈二", voice="zh-CN-YunxiNeural"),
        ],
    )
    result = draft.synthesize_draft_audio(
        plan, SETTINGS, tmp_path, pool_factory=lambda *_a, **_k: _FakePool("edge", tmp_path)
    )
    assert [item["voice"] for item in result["items"]] == [
        "zh-CN-XiaoxiaoNeural",
        "zh-CN-YunxiNeural",
    ]
