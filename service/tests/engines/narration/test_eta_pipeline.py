"""ETA 接线：pipeline 真把每段墙钟喂给 tracker，并经 on_eta 报给导出进度。

与 test_eta.py 的分工：那里测估算本身（剔除/中位数/格式），这里测「装上了」——
不然一个算得再准的 tracker 也可能因为没人调而让界面永远只有百分比。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import pipeline, synthesis
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment

_SOURCE = {"ep1": 300.0}
# 每段墙钟必须高于 eta 的缓存命中阈值（0.5 s），否则样本全被当成瞬时返回
_SEGMENT_WALL_S = 0.55


class _SlowTts:
    name = "audiocpp"

    def use_worker_slot(self, _slot: int) -> None:
        pass

    def release_worker(self) -> None:
        pass

    def capabilities(self):  # type: ignore[no-untyped-def]
        return type("Caps", (), {"supports_cloning": False})()

    def synthesize(self, _text: str, _voice: Any, out_path: Path) -> Path:
        time.sleep(_SEGMENT_WALL_S)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"RIFF")
        return out_path


def _plan(texts: list[str]) -> PlanData:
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


def test_pipeline_reports_eta_after_first_segment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(synthesis, "create_tts", lambda engine, models_dir=None, **kw: _SlowTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: 1.0)
    etas: list[float | None] = []

    pipeline.synthesize_narration_texts(
        _plan(["一" * 10, "二" * 10, "三" * 10]),
        {"tts.engine": "audiocpp", "hardware.tts_parallel": "1"},
        tmp_path / "tts",
        source_durations=_SOURCE,
        on_eta=etas.append,
    )

    assert len(etas) == 3, "每段完成都要报一次，否则进度文案不会跟着刷新"
    assert etas[0] is None, "首段含冷启，第一次回调必须给 None 而不是瞎估"
    assert etas[1] is not None and etas[1] > 0
    # 同样时长、同样字数：剩余越少估算越小
    assert etas[2] == pytest.approx(0.0)
