"""留痕信封（A3）与用量记账（A2）：业务头随上下文走，用量不串到下一条。"""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

from dramaclip.engines import llm_trace
from dramaclip.engines.semantic.llm_client import (
    LlmClient,
    _normalize_usage,
    estimate_usage,
)


def _load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_trace_context_stamps_same_id_and_nested_fields(tmp_path) -> None:
    path = tmp_path / "a.json"
    nested = tmp_path / "nested.json"
    with llm_trace.trace_context(stage="plan", job_id="j1", mode="dialogue_narration"):
        with llm_trace.trace_context(angle="逆袭"):
            llm_trace.dump_trace(nested, {"user": "u"})
        llm_trace.dump_trace(path, {"user": "u2"})
    data = _load(path)
    assert data["trace"]["stage"] == "plan"
    assert data["trace"]["job_id"] == "j1"
    assert _load(nested)["trace"]["angle"] == "逆袭"
    assert _load(nested)["trace"]["trace_id"] == data["trace"]["trace_id"]


def test_trace_ids_shared_within_context_distinct_across(tmp_path) -> None:
    first, second = tmp_path / "1.json", tmp_path / "2.json"
    with llm_trace.trace_context(stage="plan"):
        llm_trace.dump_trace(first, {})
    with llm_trace.trace_context(stage="plan"):
        llm_trace.dump_trace(second, {})
    assert _load(first)["trace"]["trace_id"] != _load(second)["trace"]["trace_id"]


def test_usage_attaches_to_current_dump_and_resets(tmp_path) -> None:
    used, fresh = tmp_path / "used.json", tmp_path / "fresh.json"
    with llm_trace.trace_context(stage="plan"):
        llm_trace.record_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
        llm_trace.record_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
        llm_trace.dump_trace(used, {})
    with llm_trace.trace_context(stage="plan"):
        llm_trace.dump_trace(fresh, {})
    assert _load(used)["trace"]["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "total_tokens": 30,
        "calls": 2,
        "estimated": False,
    }
    assert "usage" not in _load(fresh)["trace"]


def test_payload_trace_key_wins_over_envelope(tmp_path) -> None:
    path = tmp_path / "own.json"
    with llm_trace.trace_context(stage="plan"):
        llm_trace.dump_trace(path, {"trace": {"custom": 1}})
    assert _load(path)["trace"] == {"custom": 1}


def test_prompt_identity_lands_in_envelope_and_fingerprints_system(tmp_path) -> None:
    path = tmp_path / "p.json"
    with llm_trace.trace_context(stage="plan"):
        llm_trace.set_prompt_key("prompt.titles_system")
        llm_trace.stamp_prompt("系统甲")
        llm_trace.dump_trace(path, {"user": "u"})
    trace = _load(path)["trace"]
    assert trace["prompt_key"] == "prompt.titles_system"
    assert len(trace["prompt_version"]) == 10

    other = tmp_path / "q.json"
    with llm_trace.trace_context(stage="plan"):
        llm_trace.set_prompt_key("prompt.titles_system")
        llm_trace.stamp_prompt("系统乙")
        llm_trace.dump_trace(other, {"user": "u"})
    assert _load(other)["trace"]["prompt_version"] != trace["prompt_version"]


def test_prompt_identity_cleared_on_context_entry(tmp_path) -> None:
    path = tmp_path / "clean.json"
    llm_trace.set_prompt_key("prompt.genre_system")
    llm_trace.stamp_prompt("旧")
    with llm_trace.trace_context(stage="analysis"):
        llm_trace.dump_trace(path, {})
    assert "prompt_key" not in _load(path)["trace"]


def test_sse_usage_frame_is_captured_even_without_choices() -> None:
    client = object.__new__(LlmClient)
    sse = (
        b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
        b'data: {"choices":[],"usage":{"prompt_tokens":9,'
        b'"completion_tokens":3,"total_tokens":12}}\n\n'
        b"data: [DONE]\n\n"
    )
    assert client._read_sse(io.BytesIO(sse)) == "ok"
    assert client._last_usage == {
        "prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12,
    }


def test_estimate_usage_is_marked_and_normalize_rejects_garbage() -> None:
    estimated = estimate_usage("一二三四", "五六")
    assert estimated["estimated"] is True
    assert estimated["total_tokens"] == estimated["prompt_tokens"] + estimated["completion_tokens"]
    assert _normalize_usage({"prompt_tokens": "x"}) is None
    real = _normalize_usage({"prompt_tokens": 8, "completion_tokens": 2})
    assert real == {
        "prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10, "estimated": False,
    }


def test_prune_traces_removes_expired_and_caps_total(tmp_path: Path) -> None:
    """P2-4：trace 目录轮转——超 keep_days 删掉；仍超额按最旧先删到 max_files 帽内。"""
    from dramaclip.engines import llm_trace

    root = tmp_path / "llm"
    root.mkdir()

    def _touch(name: str, *, age_s: float = 0.0) -> Path:
        path = root / f"{name}.json"
        path.write_text("{}", encoding="utf-8")
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
        return path

    stale = _touch("stale", age_s=20 * 86400)
    fresh1 = _touch("fresh-1")
    fresh2 = _touch("fresh-2")

    removed = llm_trace.prune_traces(root, keep_days=14, max_files=5000)
    assert removed == 1 and not stale.exists()
    assert fresh1.exists() and fresh2.exists()

    # 总数帽：3 个 fresh 只留最新的 2 个，最旧的被删
    _touch("fresh-3")
    removed2 = llm_trace.prune_traces(root, keep_days=14, max_files=2)
    assert removed2 == 1
    assert not fresh1.exists(), "最旧的先删"
    assert fresh2.exists() and (root / "fresh-3.json").exists()

    # 目录不存在/None：零删除不抛
    assert llm_trace.prune_traces(tmp_path / "不存在") == 0
    assert llm_trace.prune_traces(None) == 0
