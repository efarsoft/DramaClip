"""LLM 余额预检：可识别余额不足，但预检自身必须 fail-open。"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from dramaclip.engines.semantic import llm_quota
from dramaclip.engines.semantic.llm_client import LlmConfig

_CONFIG = LlmConfig(base_url="https://llm.example/v1", api_key="k", model="m")


class _BillingResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _BillingResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._raw


def test_low_balance_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout: _BillingResponse({"hard_limit_usd": 0.1}),
    )

    assert llm_quota._probe_once(_CONFIG) == llm_quota.EXHAUSTED  # noqa: SLF001


def test_precheck_warns_but_remains_fail_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_quota, "probe_quota", lambda _config: llm_quota.EXHAUSTED)
    warnings: list[str] = []

    assert llm_quota.precheck_or_warn(_CONFIG, warnings.append) is True
    assert len(warnings) == 1
    assert "余额不足" in warnings[0]


def test_unsupported_billing_endpoint_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_request: object, timeout: float) -> object:
        raise urllib.error.HTTPError(
            "https://llm.example/v1/dashboard/billing/subscription",
            404,
            "not found",
            {},
            io.BytesIO(b"not found"),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fail)

    assert llm_quota._probe_once(_CONFIG) == llm_quota.SKIPPED  # noqa: SLF001
    assert llm_quota.precheck_or_warn(_CONFIG, lambda _msg: None) is True
