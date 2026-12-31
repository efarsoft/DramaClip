"""云端调用治理器：重试裁决、并发闸、取消与进程内 provider 注册表。"""

from __future__ import annotations

import io
import threading
import urllib.error
from email.message import Message

import pytest

from dramaclip.infra import cloud_governor


def _http_error(status: int, *, retry_after: str = "") -> urllib.error.HTTPError:
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(
        "https://example.invalid/generation",
        status,
        "error",
        headers,
        io.BytesIO(b'{"code":"Throttling"}'),
    )


def test_retry_decision_honors_retry_after_for_429() -> None:
    policy = cloud_governor.CloudPolicy()
    decision = cloud_governor.retry_decision(
        _http_error(429, retry_after="7"), 1, policy
    )

    assert decision.should_retry is True
    assert decision.reason == "rate_limited"
    assert decision.delay_s == 7.0
    assert decision.http_status == 429


def test_retry_decision_does_not_retry_normal_4xx() -> None:
    decision = cloud_governor.retry_decision(
        _http_error(400), 1, cloud_governor.CloudPolicy()
    )

    assert decision.should_retry is False
    assert decision.reason == "http_4xx"


def test_execute_retries_server_error_then_succeeds() -> None:
    governor = cloud_governor.CloudGovernor("test", cloud_governor.CloudPolicy(jitter_ratio=0))
    attempts = 0
    retries: list[cloud_governor.RetryDecision] = []

    def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _http_error(503)
        return "ok"

    result = governor.execute(
        operation,
        sleep=lambda _seconds: None,
        on_retry=lambda decision, _exc: retries.append(decision),
    )

    assert result == "ok"
    assert attempts == 2
    assert retries[0].reason == "http_5xx"
    assert retries[0].delay_s == 5.0


def test_execute_does_not_retry_400() -> None:
    governor = cloud_governor.CloudGovernor("test", cloud_governor.CloudPolicy())
    attempts = 0

    def operation() -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("bad request") from _http_error(400)

    with pytest.raises(RuntimeError, match="bad request"):
        governor.execute(operation, sleep=lambda _seconds: None)

    assert attempts == 1


def test_cancel_before_retry_stops_next_attempt() -> None:
    governor = cloud_governor.CloudGovernor("test", cloud_governor.CloudPolicy())
    cancel = threading.Event()
    attempts = 0

    def operation() -> None:
        nonlocal attempts
        attempts += 1
        cancel.set()
        raise _http_error(429)

    with pytest.raises(cloud_governor.CloudCallCancelled):
        governor.execute(
            operation, cancel_event=cancel, sleep=lambda _seconds: None
        )

    assert attempts == 1


def test_concurrency_permit_is_bounded_and_released() -> None:
    governor = cloud_governor.CloudGovernor(
        "test", cloud_governor.CloudPolicy(max_concurrency=2)
    )
    release = threading.Event()
    active = 0
    peak = 0
    condition = threading.Condition()

    def operation() -> None:
        nonlocal active, peak
        with condition:
            active += 1
            peak = max(peak, active)
            condition.notify_all()
        try:
            release.wait(timeout=2)
        finally:
            with condition:
                active -= 1
                condition.notify_all()

    threads = [threading.Thread(target=governor.execute, args=(operation,)) for _ in range(3)]
    for thread in threads:
        thread.start()

    with condition:
        assert condition.wait_for(lambda: active == 2, timeout=2)
        assert peak == 2
    release.set()
    for thread in threads:
        thread.join(timeout=3)

    assert active == 0


def test_rate_limit_cooldown_paces_without_configured_qps() -> None:
    now = {"value": 100.0}
    sleeps: list[float] = []
    governor = cloud_governor.CloudGovernor(
        "test",
        cloud_governor.CloudPolicy(qps=0.0),
        clock=lambda: now["value"],
    )

    governor.note_rate_limit(12.0)

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now["value"] += seconds

    governor.execute(lambda: "ok", sleep=sleep)

    assert sleeps == [pytest.approx(12.0)]


def test_qps_pacing_uses_injected_clock_and_sleep() -> None:
    clock = {"now": 100.0}
    sleeps: list[float] = []
    governor = cloud_governor.CloudGovernor(
        "test", cloud_governor.CloudPolicy(max_concurrency=1, qps=2.0),
        clock=lambda: clock["now"],
    )

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock["now"] += seconds

    governor.execute(lambda: None, sleep=sleep)
    governor.execute(lambda: None, sleep=sleep)

    assert sleeps == [0.5]


def test_circuit_opens_after_consecutive_terminal_outages_and_recovers() -> None:
    now = 100.0
    governor = cloud_governor.CloudGovernor(
        "test",
        cloud_governor.CloudPolicy(
            max_attempts=1,
            circuit_failure_threshold=2,
            circuit_open_s=10.0,
        ),
        clock=lambda: now,
    )

    def fail_server() -> None:
        raise _http_error(503)

    for _ in range(2):
        with pytest.raises(urllib.error.HTTPError):
            governor.execute(fail_server, sleep=lambda _seconds: None)

    assert governor.circuit_state() == "open"
    calls = 0

    def unexpected_call() -> None:
        nonlocal calls
        calls += 1

    with pytest.raises(cloud_governor.CloudCircuitOpenError):
        governor.execute(unexpected_call, sleep=lambda _seconds: None)
    assert calls == 0

    now += 11.0
    with pytest.raises(urllib.error.HTTPError):
        governor.execute(fail_server, sleep=lambda _seconds: None)
    assert governor.circuit_state() == "open"

    now += 11.0
    assert governor.execute(lambda: "recovered") == "recovered"
    assert governor.circuit_state() == "closed"


def test_successful_or_client_error_call_resets_circuit_failures() -> None:
    governor = cloud_governor.CloudGovernor(
        "test",
        cloud_governor.CloudPolicy(
            max_attempts=1,
            circuit_failure_threshold=2,
        ),
    )

    def fail(status: int) -> None:
        raise _http_error(status)

    with pytest.raises(urllib.error.HTTPError):
        governor.execute(lambda: fail(503))
    governor.execute(lambda: "ok")
    with pytest.raises(urllib.error.HTTPError):
        governor.execute(lambda: fail(503))
    with pytest.raises(urllib.error.HTTPError):
        governor.execute(lambda: fail(400))
    with pytest.raises(urllib.error.HTTPError):
        governor.execute(lambda: fail(503))

    assert governor.circuit_state() == "closed"


def test_cancelled_half_open_probe_releases_slot() -> None:
    now = 0.0
    cancel = threading.Event()
    governor = cloud_governor.CloudGovernor(
        "test",
        cloud_governor.CloudPolicy(
            max_attempts=1,
            circuit_failure_threshold=1,
            circuit_open_s=10.0,
        ),
        clock=lambda: now,
    )

    with pytest.raises(urllib.error.HTTPError):
        governor.execute(lambda: (_ for _ in ()).throw(_http_error(503)))

    now = 11.0
    cancel.set()
    with pytest.raises(cloud_governor.CloudCallCancelled):
        governor.execute(lambda: None, cancel_event=cancel)

    cancel.clear()
    assert governor.execute(lambda: "ok") == "ok"
    assert governor.circuit_state() == "closed"


def test_registry_reuses_governor_for_same_provider_model() -> None:
    cloud_governor.reset_governors()
    first = cloud_governor.governor_for(
        "asr", "bailian", "qwen-audio-x", "https://example.invalid",
        cloud_governor.CloudPolicy(max_concurrency=3),
    )
    second = cloud_governor.governor_for(
        "asr", "bailian", "qwen-audio-x", "https://example.invalid/",
        cloud_governor.CloudPolicy(max_concurrency=9),
    )
    other_model = cloud_governor.governor_for(
        "asr", "bailian", "other-model", "https://example.invalid"
    )

    assert first is second
    assert first.policy.max_concurrency == 3
    assert other_model is not first
    cloud_governor.reset_governors()
