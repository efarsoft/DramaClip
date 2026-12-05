"""trace 安全：递归脱敏、并发唯一命名、失败可见与大小轮转。"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dramaclip.engines import llm_trace


def test_trace_filename_uses_context_identity_and_trace_id() -> None:
    with llm_trace.trace_context(
        job_id="job-1",
        angle="逆袭/绑架",
        variant_index=3,
        trace_id="trace-abc",
    ):
        name = llm_trace.trace_filename("retell", round_index=2)

    assert name == "retell_job-1_逆袭_绑架_3_r2_trace-abc.json"


def test_trace_filename_without_context_is_unique() -> None:
    first = llm_trace.trace_filename("retell", round_index=1)
    second = llm_trace.trace_filename("retell", round_index=1)

    assert first != second
    assert first.startswith("retell_job_angle_0_r1_")
    assert second.startswith("retell_job_angle_0_r1_")


def test_trace_redacts_nested_secrets_without_losing_fields(tmp_path: Path) -> None:
    path = tmp_path / "trace.json"
    with llm_trace.trace_context(stage="plan", job_id="j1"):
        llm_trace.record_usage({"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})
        llm_trace.dump_trace(
            path,
            {
                "system": "sk-abcdef1234567890",
                "raw": {"items": [{"text": "Bearer abcdef1234567890"}]},
            },
        )
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    assert "sk-abcdef1234567890" not in text
    assert "Bearer abcdef1234567890" not in text
    assert data["trace"]["stage"] == "plan"
    assert data["trace"]["usage"]["calls"] == 1
    assert data["raw"]["items"][0]["text"] == "[REDACTED]"


def test_concurrent_dumps_to_same_path_are_all_preserved(tmp_path: Path) -> None:
    path = tmp_path / "same.json"
    barrier = threading.Barrier(16)

    def write(index: int) -> None:
        barrier.wait()
        llm_trace.dump_trace(path, {"index": index})

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(write, range(16)))
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 16
    indices = {json.loads(file.read_text(encoding="utf-8"))["index"] for file in files}
    assert indices == set(range(16))


def test_trace_write_failure_is_logged_and_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(llm_trace, "atomic_write_json", fail)
    with caplog.at_level(logging.WARNING, logger=llm_trace.__name__):
        llm_trace.dump_trace(tmp_path / "trace.json", {"user": "u"})
    assert "LLM trace 写入失败" in caplog.text
    assert "disk full" in caplog.text


def test_prune_traces_enforces_byte_cap(tmp_path: Path) -> None:
    root = tmp_path / "llm"
    root.mkdir()
    paths: list[Path] = []
    for index in range(3):
        path = root / f"{index}.json"
        path.write_bytes(b"x" * 60)
        stamp = time.time() - (3 - index)
        os.utime(path, (stamp, stamp))
        paths.append(path)
    removed = llm_trace.prune_traces(root, keep_days=1, max_files=10, max_bytes=100)
    assert removed == 2
    assert not paths[0].exists() and not paths[1].exists()
    assert paths[2].exists()
