"""semantic 层 LLM 降级时的失败分类留痕（#235）。

enhance 的既有韧性是「任何 LLM 失败都降级到本地规则、绝不抛出」；这里只验证
失败分类被记进 llm_trace 批次桶，不改变降级结果，也不记异常正文。
"""

from __future__ import annotations

import urllib.error
from types import SimpleNamespace

import pytest

from dramaclip.engines import llm_trace
from dramaclip.engines.semantic import pipeline
from dramaclip.engines.semantic.llm_client import LlmQuotaExceeded, LlmUnavailable


def _raw():
    return SimpleNamespace(asr_segments=[], scenes=[], audio=None)


def _patch_local_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    # 已配置：让 enhance 构造出非 None client；真正的 LLM 由 score 桩触发失败。
    monkeypatch.setattr(pipeline, "client_or_none", lambda _settings: object())
    # genre 与高光排序与本测试无关，桩成稳定兜底，避免构造真实音频特征。
    monkeypatch.setattr(pipeline.genre, "classify", lambda *_a, **_k: "")
    monkeypatch.setattr(pipeline.ranker, "rank_highlights", lambda *_a, **_k: [])


def test_quota_failure_is_recorded_but_still_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_local_fallbacks(monkeypatch)

    def fake_scores(_segments, _scenes, client, **_kwargs):
        if client is not None:
            raise LlmQuotaExceeded("quota exhausted")
        return []

    monkeypatch.setattr(pipeline.conflict, "score_scenes", fake_scores)

    with llm_trace.trace_context(stage="analysis"):
        result = pipeline.enhance(_raw(), {})
        failures = llm_trace.current_failures()

    assert result.conflict_scores == []
    assert failures == {"conflict": "LlmQuotaExceeded"}


def test_wrapped_http_429_is_classified_as_rate_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_local_fallbacks(monkeypatch)
    http_err = urllib.error.HTTPError(
        "https://example.invalid/x", 429, "rate", {}, None
    )

    def fake_scores(_segments, _scenes, client, **_kwargs):
        if client is not None:
            raise LlmUnavailable("请求失败: 429 重试耗尽") from http_err
        return []

    monkeypatch.setattr(pipeline.conflict, "score_scenes", fake_scores)

    with llm_trace.trace_context(stage="analysis"):
        pipeline.enhance(_raw(), {})
        failures = llm_trace.current_failures()

    assert failures == {"conflict": "rate_limited"}


def test_local_client_none_records_no_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 未配置 LLM：client 为 None，走纯本地路径，不算云端失败。
    monkeypatch.setattr(pipeline, "client_or_none", lambda _settings: None)
    monkeypatch.setattr(pipeline.genre, "classify", lambda *_a, **_k: "")
    monkeypatch.setattr(pipeline.ranker, "rank_highlights", lambda *_a, **_k: [])
    monkeypatch.setattr(
        pipeline.conflict, "score_scenes", lambda *_a, **_k: []
    )

    with llm_trace.trace_context(stage="analysis"):
        pipeline.enhance(_raw(), {})
        assert llm_trace.current_failures() == {}
