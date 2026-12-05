"""tools 产物清理：运行时保护、在跑保护、容量/条数轮转与用量。"""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

from dramaclip.api import tools as tools_api
from dramaclip.transport.rpc import Router, RpcRequest


def _job(root: Path, name: str, *, size: int = 10, age_s: float = 0) -> Path:
    path = root / "tools" / name
    path.mkdir(parents=True)
    (path / "copy.txt").write_bytes(b"x" * size)
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


def test_usage_excludes_llama_runtime_and_unknown_dirs(tmp_path: Path) -> None:
    job = _job(tmp_path, "a" * 32, size=100)
    runtime = tmp_path / "tools" / "llama.cpp"
    runtime.mkdir()
    (runtime / "llama-server.exe").write_bytes(b"x" * 500)
    unknown = tmp_path / "tools" / "not-a-job"
    unknown.mkdir()
    (unknown / "keep.bin").write_bytes(b"x" * 700)
    usage = tools_api.tool_output_usage(tmp_path)
    assert usage["bytes"] == 100
    assert usage["job_dirs"] == 1
    assert usage["over_capacity"] is False
    assert job.exists() and runtime.exists() and unknown.exists()


def test_cleanup_preserves_runtime_and_active_job(tmp_path: Path) -> None:
    active = _job(tmp_path, "a" * 32, age_s=30 * 86400)
    stale = _job(tmp_path, "b" * 32, age_s=30 * 86400)
    runtime = tmp_path / "tools" / "llama.cpp"
    runtime.mkdir()
    (runtime / "llama-server.exe").write_bytes(b"runtime")
    result = tools_api.cleanup_tool_outputs(
        tmp_path, keep_days=14, protected_job_ids={active.name}
    )
    assert result["removed"] == 1
    assert active.exists() and runtime.exists()
    assert not stale.exists()


def test_cleanup_removes_expired_tts_cache(tmp_path: Path) -> None:
    cache = tmp_path / "tools" / "tts"
    cache.mkdir(parents=True)
    stale = cache / "stale.mp3"
    fresh = cache / "fresh.mp3"
    stale.write_bytes(b"x" * 10)
    fresh.write_bytes(b"x" * 10)
    stamp = time.time() - 30 * 86400
    os.utime(stale, (stamp, stamp))
    result = tools_api.cleanup_tool_outputs(tmp_path, keep_days=14, max_bytes=1000)
    assert result["removed"] == 1
    assert not stale.exists() and fresh.exists()


def test_usage_and_cleanup_rpc_results_match_models(tmp_path: Path) -> None:
    context = SimpleNamespace(data_dir=tmp_path, cancel_events=set())
    router = Router()
    tools_api.register(router, context)  # type: ignore[arg-type]
    usage = router.dispatch(RpcRequest(id="u", method="tools.usage", params={}))
    cleanup = router.dispatch(RpcRequest(id="c", method="tools.cleanup", params={}))
    assert usage.error is None and usage.result is not None
    assert cleanup.error is None and cleanup.result is not None


def test_cleanup_enforces_job_count_and_byte_cap(tmp_path: Path) -> None:
    oldest = _job(tmp_path, "a" * 32, size=80, age_s=30)
    middle = _job(tmp_path, "b" * 32, size=80, age_s=20)
    newest = _job(tmp_path, "c" * 32, size=80, age_s=10)
    result = tools_api.cleanup_tool_outputs(tmp_path, max_jobs=1, max_bytes=1000)
    assert result["removed"] == 2
    assert not oldest.exists() and not middle.exists() and newest.exists()

    big = _job(tmp_path, "d" * 32, size=200)
    result2 = tools_api.cleanup_tool_outputs(tmp_path, max_jobs=10, max_bytes=100)
    assert result2["removed"] == 2
    assert not newest.exists() and not big.exists()
    assert result2["remaining_bytes"] == 0
    assert result2["over_capacity"] is False
