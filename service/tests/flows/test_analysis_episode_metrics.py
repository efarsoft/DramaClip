"""单集分析指标的层级去重契约。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from dramaclip.flows.analysis_episode import _record_episode_metrics
from dramaclip.infra.stage_clock import StageClock


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_episode_duration_does_not_sum_parent_and_child_spans(tmp_path: Path) -> None:
    fake = _FakeClock()
    clock = StageClock(fake)

    with clock.stage("转写/场景/音频"):
        fake.now += 12.0
        clock.record("ASR转写", 9.0)
        clock.record("场景检测", 2.0)
    with clock.stage("语义层"):
        fake.now += 5.0

    _record_episode_metrics(
        SimpleNamespace(data_dir=tmp_path),
        index=1,
        total=1,
        stored=None,
        clock=clock,
    )

    metrics_file = tmp_path / "logs" / "metrics.jsonl"
    row = json.loads(metrics_file.read_text(encoding="utf-8").splitlines()[0])
    assert row["duration_s"] == 17.0
    assert row["top_level_stages"] == {
        "转写/场景/音频": 12.0,
        "语义层": 5.0,
    }
    # 明细阶段仍保留，供 ASR/场景等子项 P50 聚合。
    assert row["stages"]["ASR转写"] == 9.0
    assert row["stages"]["转写/场景/音频"] == 12.0
