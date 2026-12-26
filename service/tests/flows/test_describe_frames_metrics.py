"""画面理解批次指标：flow 开桶接收 runtime 发布并落 vision_batch。

runtime 与 flow 之间用 ContextVar 桶解耦，会话本身不新增参数；这里用假会话在
 describe_episode 内按真实契约 publish 聚合标量，验证落盘与 engine_kind 分类，
以及失败时不产出半成品事件。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from dramaclip.engines import vision_telemetry
from dramaclip.engines.vision import runtime as vision_runtime
from dramaclip.flows import analysis_episode


def _context(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        work_dir=tmp_path,
        data_dir=tmp_path,
        settings={},
        notifier=SimpleNamespace(log=lambda *args, **kwargs: None),
    )


_EPISODE = {
    "source_path": "ep.mp4",
    "duration": 60.0,
    "episode_number": 1,
}


def _publish_sample() -> None:
    vision_telemetry.publish(
        {
            "frames_sampled": 8,
            "groups": 2,
            "group_workers": 1,
            "descriptions": 8,
            "sample_wall_s": 0.5,
            "request_wall_s": 2.0,
            "group_call_wall_s": 2.0,
            "group_call_max_s": 1.1,
        }
    )


class _LocalVision:
    def describe_episode(self, *args: object, **kwargs: object):
        _publish_sample()
        return [{"t": 1.0}]


def _read_events(data_dir: Path) -> list[dict]:
    path = data_dir / "logs" / "metrics.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_describe_frames_records_local_batch(tmp_path: Path) -> None:
    frames = analysis_episode._describe_frames(
        _context(tmp_path),
        _LocalVision(),
        dict(_EPISODE, source_path=str(tmp_path / "ep.mp4")),
        "ep-1",
        lambda *args: None,
    )

    assert frames == [{"t": 1.0}]
    events = [row for row in _read_events(tmp_path) if row["event"] == "vision_batch"]
    assert len(events) == 1
    row = events[0]
    assert row["engine_kind"] == "local"
    assert row["groups"] == 2
    assert row["frames_sampled"] == 8
    assert row["descriptions"] == 8
    assert row["group_call_max_s"] == 1.1


def test_describe_frames_marks_cloud_kind(tmp_path: Path) -> None:
    session = vision_runtime.CloudVisionSession(
        base_url="https://example.invalid/v1", api_key="k", model="qwen-vl"
    )

    def fake_describe(*args: object, **kwargs: object):
        _publish_sample()
        return []

    session.describe_episode = fake_describe  # type: ignore[method-assign]

    analysis_episode._describe_frames(
        _context(tmp_path),
        session,
        dict(_EPISODE, source_path=str(tmp_path / "ep.mp4")),
        "ep-1",
        lambda *args: None,
    )

    rows = [row for row in _read_events(tmp_path) if row["event"] == "vision_batch"]
    assert len(rows) == 1
    assert rows[0]["engine_kind"] == "cloud"


class _FailingVision:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error or RuntimeError("视觉端点 500")

    def describe_episode(self, *args: object, **kwargs: object):
        # 真实 runtime 只在全部组成功后 publish；失败时桶为空且异常上抛。
        raise self._error


def test_describe_frames_failure_records_failed_event(tmp_path: Path) -> None:
    frames = analysis_episode._describe_frames(
        _context(tmp_path),
        _FailingVision(),
        dict(_EPISODE, source_path=str(tmp_path / "ep.mp4")),
        "ep-1",
        lambda *args: None,
    )

    assert frames == []
    rows = _read_events(tmp_path)
    assert not [row for row in rows if row["event"] == "vision_batch"]
    failed = [row for row in rows if row["event"] == "vision_batch_failed"]
    assert len(failed) == 1
    assert failed[0]["engine_kind"] == "local"
    assert failed[0]["error_kind"] == "RuntimeError"
    assert failed[0]["wall_s"] >= 0.0


def test_describe_frames_failure_classifies_http_status(tmp_path: Path) -> None:
    import urllib.error

    http_err = urllib.error.HTTPError(
        "https://example.invalid/v1", 429, "Too Many Requests", {}, None
    )
    wrapped = RuntimeError("云端视觉请求失败 HTTP 429")
    wrapped.__cause__ = http_err

    analysis_episode._describe_frames(
        _context(tmp_path),
        _FailingVision(wrapped),
        dict(_EPISODE, source_path=str(tmp_path / "ep.mp4")),
        "ep-1",
        lambda *args: None,
    )

    failed = [
        row
        for row in _read_events(tmp_path)
        if row["event"] == "vision_batch_failed"
    ]
    assert len(failed) == 1
    assert failed[0]["error_kind"] == "rate_limited"
    assert failed[0]["http_status"] == 429


def test_describe_frames_cancellation_records_no_failure(tmp_path: Path) -> None:
    cancelled = RuntimeError("已取消")
    cancelled.cancelled = True  # type: ignore[attr-defined]

    frames = analysis_episode._describe_frames(
        _context(tmp_path),
        _FailingVision(cancelled),
        dict(_EPISODE, source_path=str(tmp_path / "ep.mp4")),
        "ep-1",
        lambda *args: None,
    )

    assert frames == []
    assert not [
        row
        for row in _read_events(tmp_path)
        if row["event"] in {"vision_batch", "vision_batch_failed"}
    ]
