"""云端视觉多图组并发：请求可并行，帧结果必须按组序归并、时间偏移不错位。

本地 llama-server 单进程仍走串行（group_workers=1）；这些用例不发真实网络，
ask_group 全部替身，只验证 _describe_with 的调度与归并合同。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from dramaclip.engines import vision_telemetry
from dramaclip.engines.vision import runtime


def _write_frames(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    """替身抽帧：按 sample_frames_args 末尾的 pattern 落 count 张占位 PNG。"""

    def fake_run(args: list[str], **_kwargs: object) -> None:
        pattern = str(args[-1])
        for index in range(1, count + 1):
            Path(pattern % index).write_bytes(b"png")

    monkeypatch.setattr(runtime.runner, "run", fake_run)


def _first_frame_index(frames: list[Path]) -> int:
    digits = "".join(ch for ch in frames[0].stem if ch.isdigit())
    return int(digits or "0")


def _group_text(group_index: int, size: int) -> str:
    rows = [
        {
            "index": i,
            "shot": "特写",
            "scene": f"g{group_index}",
            "people": "",
            "action": "",
            "mood": "",
        }
        for i in range(1, size + 1)
    ]
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)


def test_cloud_groups_run_concurrently_but_frames_stay_ordered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    count, episode_s = 16, 64.0
    _write_frames(monkeypatch, count)
    barrier = threading.Barrier(3)
    lock = threading.Lock()
    active = 0
    peak = 0

    def ask(frames: list[Path], total: int) -> str:
        nonlocal active, peak
        first = _first_frame_index(frames)
        group_index = (first - 1) // runtime._FRAMES_PER_REQUEST
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            # 前三个组在屏障处汇合，确定性地证明它们同时在飞（并发上限 3）。
            if group_index < 3:
                barrier.wait(timeout=5)
            return _group_text(group_index, len(frames))
        finally:
            with lock:
                active -= 1

    frames_out = runtime._describe_with(
        tmp_path / "ep.mp4",
        episode_s,
        tmp_path / "work",
        count=count,
        width=640,
        on_progress=None,
        ask_group=ask,
        group_workers=runtime._CLOUD_GROUP_WORKERS,
    )

    assert 2 <= peak <= runtime._CLOUD_GROUP_WORKERS, "云端组应当并发请求"
    assert len(frames_out) == count
    # 即使完成顺序由屏障/调度决定，scene 必须严格按帧时间序归并为 g0×4,g1×4,...
    expected_scenes = [
        f"g{i // runtime._FRAMES_PER_REQUEST}" for i in range(count)
    ]
    assert [frame["scene"] for frame in frames_out] == expected_scenes
    # 第二组第一帧的全局偏移是 4：t=(4+1-0.5)*(64/16)=18.0。乱序归并会错位。
    assert frames_out[4]["t"] == pytest.approx(18.0)
    times = [frame["t"] for frame in frames_out]
    assert times == sorted(times)


def test_default_workers_keep_groups_serial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_frames(monkeypatch, 8)
    lock = threading.Lock()
    active = 0
    peak = 0

    def ask(frames: list[Path], total: int) -> str:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            group_index = (_first_frame_index(frames) - 1) // runtime._FRAMES_PER_REQUEST
            return _group_text(group_index, len(frames))
        finally:
            with lock:
                active -= 1

    runtime._describe_with(
        tmp_path / "ep.mp4",
        60.0,
        tmp_path / "work",
        count=8,
        width=640,
        on_progress=None,
        ask_group=ask,
    )

    assert peak == 1, "本地/默认路径必须逐组串行，不给单推理进程叠加并发"


def test_group_failure_propagates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_frames(monkeypatch, 16)

    def ask(frames: list[Path], total: int) -> str:
        group_index = (_first_frame_index(frames) - 1) // runtime._FRAMES_PER_REQUEST
        if group_index == 2:
            raise RuntimeError("云端视觉 500")
        return _group_text(group_index, len(frames))

    with pytest.raises(RuntimeError, match="云端视觉 500"):
        runtime._describe_with(
            tmp_path / "ep.mp4",
            64.0,
            tmp_path / "work",
            count=16,
            width=640,
            on_progress=None,
            ask_group=ask,
            group_workers=3,
        )


def test_cancelled_before_request_makes_no_cloud_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_frames(monkeypatch, 16)
    cancel = threading.Event()
    cancel.set()
    asked: list[int] = []

    def ask(frames: list[Path], total: int) -> str:
        asked.append(_first_frame_index(frames))
        return _group_text(0, len(frames))

    with pytest.raises(runtime.runner.FfmpegError):
        runtime._describe_with(
            tmp_path / "ep.mp4",
            64.0,
            tmp_path / "work",
            count=16,
            width=640,
            on_progress=None,
            ask_group=ask,
            cancel=cancel,
            group_workers=3,
        )

    assert asked == [], "取消后排队中的组不应再发起云端请求"


def test_cloud_session_passes_concurrent_workers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, object] = {}

    def fake_describe(*args: object, **kwargs: object) -> list[dict[str, object]]:
        captured.update(kwargs)
        return []

    monkeypatch.setattr(runtime, "_describe_with", fake_describe)
    session = runtime.CloudVisionSession(
        base_url="https://example.com/v1", api_key="k", model="qwen-vl"
    )
    session.describe_episode(tmp_path / "ep.mp4", 60.0, tmp_path / "work")

    assert captured["group_workers"] == runtime._CLOUD_GROUP_WORKERS
    assert runtime._CLOUD_GROUP_WORKERS > 1


def test_successful_run_publishes_batch_timings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    count, episode_s = 16, 64.0
    _write_frames(monkeypatch, count)

    def ask(frames: list[Path], total: int) -> str:
        group_index = (_first_frame_index(frames) - 1) // runtime._FRAMES_PER_REQUEST
        time.sleep(0.01)
        return _group_text(group_index, len(frames))

    with vision_telemetry.vision_batch() as stats:
        frames_out = runtime._describe_with(
            tmp_path / "ep.mp4",
            episode_s,
            tmp_path / "work",
            count=count,
            width=640,
            on_progress=None,
            ask_group=ask,
            group_workers=3,
        )

    assert len(frames_out) == count
    assert stats["frames_sampled"] == 16
    assert stats["groups"] == 4
    assert stats["group_workers"] == 3
    assert stats["descriptions"] == 16
    assert stats["sample_wall_s"] >= 0.0
    assert stats["request_wall_s"] >= 0.0
    # 组耗时之和是各请求工作量，必不小于最慢单组；并发下通常大于请求墙钟。
    assert stats["group_call_max_s"] >= 0.01
    assert stats["group_call_wall_s"] >= stats["group_call_max_s"]


def test_failed_run_does_not_publish_partial_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_frames(monkeypatch, 16)

    def ask(frames: list[Path], total: int) -> str:
        group_index = (_first_frame_index(frames) - 1) // runtime._FRAMES_PER_REQUEST
        if group_index == 1:
            raise RuntimeError("boom")
        return _group_text(group_index, len(frames))

    with pytest.raises(RuntimeError, match="boom"), vision_telemetry.vision_batch() as stats:
        runtime._describe_with(
            tmp_path / "ep.mp4",
            64.0,
            tmp_path / "work",
            count=16,
            width=640,
            on_progress=None,
            ask_group=ask,
            group_workers=3,
        )

    assert stats == {}, "失败/取消路径不应留下半成品批次指标"
