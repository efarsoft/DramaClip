"""并行配音槽位：一台引擎一个槽位、多段真的分发到不同实例、用完即还。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import pipeline, synthesis
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment

_DURATION_S = 1.0
_SOURCE = {"ep1": 300.0}


class _SlotTts:
    """记录自己被绑到哪个槽位、合成过哪些文案的替身引擎。"""

    name = "audiocpp"

    def __init__(self) -> None:
        self.slot: int | None = None
        self.texts: list[str] = []
        self.released = False

    def use_worker_slot(self, slot: int) -> None:
        self.slot = slot

    def release_worker(self) -> None:
        self.released = True

    def capabilities(self):  # type: ignore[no-untyped-def]
        return type("Caps", (), {"supports_cloning": False})()

    def synthesize(self, text: str, _voice: Any, out_path: Path) -> Path:
        self.texts.append(text)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"RIFF")
        return out_path


def _plan(*texts: str) -> PlanData:
    items = [NarrationText(id=f"n{i}", text=text) for i, text in enumerate(texts)]
    timeline = [
        TimelineSegment(
            episode_id="ep1",
            start=i * 10.0,
            end=i * 10.0 + 8.0,
            audio="narration",
            narration_id=f"n{i}",
        )
        for i in range(len(texts))
    ]
    return PlanData(mode="full_narration", timeline=timeline, narration_texts=items)


def _install(monkeypatch: pytest.MonkeyPatch, made: list[_SlotTts]) -> None:
    def fake_create(engine: str, models_dir: Any = None, **kwargs: Any) -> Any:
        assert engine == "audiocpp"
        one = _SlotTts()
        made.append(one)
        return one

    monkeypatch.setattr(synthesis, "create_tts", fake_create)
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: _DURATION_S)


def test_parallel_slots_get_distinct_engine_instances(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    made: list[_SlotTts] = []
    _install(monkeypatch, made)
    plan = _plan("一", "二", "三", "四")
    settings = {"tts.engine": "audiocpp", "hardware.tts_parallel": "2"}

    laid = pipeline.synthesize_narration_texts(
        plan, settings, tmp_path / "tts", source_durations=_SOURCE
    )

    # 两个槽位 = 两套引擎实例，各自绑自己的槽位号
    assert [engine.slot for engine in made] == [0, 1]
    # 四段全部落地，且确实分到了两台实例上（并行分片，不是只有一个干活）
    voiced = {item.id: item.audio_path for item in laid.narration_texts}
    assert len(voiced) == 4
    assert all(path for path in voiced.values())
    spoken = [text for engine in made for text in engine.texts]
    assert sorted(spoken) == sorted(["一", "二", "三", "四"])
    assert all(engine.texts for engine in made), "有一个槽位一段都没分到，分片没生效"
    # 槽位 1 的 worker 用完即还（槽位 0 留给定向重写继续用）
    assert made[1].released is True
    assert made[0].released is False


def test_single_slot_keeps_serial_shape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    made: list[_SlotTts] = []
    _install(monkeypatch, made)
    settings = {"tts.engine": "audiocpp", "hardware.tts_parallel": "1"}

    pipeline.synthesize_narration_texts(
        _plan("一", "二"), settings, tmp_path / "tts", source_durations=_SOURCE
    )

    assert len(made) == 1, "显式 1 槽位不该多造引擎"
    assert made[0].released is False


def test_missing_setting_stays_serial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    made: list[_SlotTts] = []
    _install(monkeypatch, made)
    # 缺键当串行：手搭 settings 的脚本/测试不会因为「自动档」凭空多开 worker
    pipeline.synthesize_narration_texts(
        _plan("一"), {"tts.engine": "audiocpp"}, tmp_path / "tts", source_durations=_SOURCE
    )
    assert len(made) == 1
