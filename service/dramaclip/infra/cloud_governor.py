"""进程内云端调用治理：并发闸、QPS 间隔、统一退避与 provider 级注册表。

V1 只承载无业务状态的传输策略：请求体构造、厂商错误解析、音频落盘和业务降级仍
留在各引擎。治理器按 ``provider + base_url + domain + model`` 复用，使同一 sidecar
内多个分析作业/切片池不会各自为政地打向同一模型。

注意：超时只代表调用方不再等待，不能证明厂商未收到请求或未计费；因此这里的重试
预算必须保守，不能把长耗时生成接口当成幂等查询无限重试。
"""

from __future__ import annotations

import threading
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import NamedTuple, TypeVar

from dramaclip.infra.cloud_errors import classify_cloud_error

_RETRYABLE_4XX = frozenset({408, 409, 425, 429})
_DEFAULT_NETWORK_BACKOFF = (5.0, 15.0)
_DEFAULT_RATE_BACKOFF = (10.0, 30.0)
_DEFAULT_SERVER_BACKOFF = (5.0, 15.0)
_CIRCUIT_FAILURE_REASONS = frozenset(
    {"rate_limited", "http_5xx", "timeout", "network"}
)
T = TypeVar("T")


class CloudCallCancelled(RuntimeError):
    """调用在重试等待前被取消；已发出的单次 HTTP 请求不保证被远端中止。"""


class CloudCircuitOpenError(RuntimeError):
    """熔断打开期间未发出请求；``retry_after_s`` 是建议等待时间。"""

    def __init__(self, key: str, retry_after_s: float) -> None:
        self.key = key
        self.retry_after_s = max(0.0, retry_after_s)
        super().__init__(
            f"云端服务暂时不可用，熔断中，建议 {self.retry_after_s:.0f}s 后重试"
        )


@dataclass(frozen=True)
class CloudPolicy:
    """单个 provider/model 键的进程内策略。

    ``qps<=0`` 表示不做客户端匀速限制（并发闸仍生效）；具体数值应来自厂商配额、
    控制台限流或真实 429 校准，不能把本类默认值当成官方 QPS。
    """

    max_concurrency: int = 4
    qps: float = 0.0
    max_attempts: int = 3
    network_backoff: tuple[float, ...] = _DEFAULT_NETWORK_BACKOFF
    rate_backoff: tuple[float, ...] = _DEFAULT_RATE_BACKOFF
    server_backoff: tuple[float, ...] = _DEFAULT_SERVER_BACKOFF
    max_retry_after_s: float = 60.0
    jitter_ratio: float = 0.0
    #: 连续多少个逻辑调用以限流/服务端/网络终态失败后熔断；<=0 关闭熔断。
    circuit_failure_threshold: int = 5
    circuit_open_s: float = 30.0


class RetryDecision(NamedTuple):
    should_retry: bool
    delay_s: float
    reason: str
    http_status: int | None


def _http_error_in_chain(exc: BaseException) -> urllib.error.HTTPError | None:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, urllib.error.HTTPError):
            return current
        current = current.__cause__ or current.__context__
    return None


def parse_retry_after(value: str | None) -> float | None:
    """解析 Retry-After 的秒数或 HTTP 日期；无法识别时返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        retry_at = parsedate_to_datetime(text)
        if retry_at is None:
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        return max(0.0, (retry_at.timestamp() - time.time()))
    except (TypeError, ValueError, OverflowError):
        return None


def _backoff(policy: CloudPolicy, reason: str) -> tuple[float, ...]:
    if reason == "rate_limited":
        return policy.rate_backoff
    if reason == "http_5xx":
        return policy.server_backoff
    if reason in {"timeout", "network"}:
        return policy.network_backoff
    return ()


def retry_decision(
    exc: BaseException, failed_attempt: int, policy: CloudPolicy
) -> RetryDecision:
    """根据异常因果链决定是否重试及等待秒数；``failed_attempt`` 从 1 开始。"""
    kind, status = classify_cloud_error(exc)
    http_error = _http_error_in_chain(exc)
    if http_error is not None:
        status = int(getattr(http_error, "code", status or 0) or 0) or status

    retryable_status = status in _RETRYABLE_4XX or (
        status is not None and 500 <= status < 600
    )
    retryable_kind = kind in {"rate_limited", "http_5xx", "timeout", "network"}
    can_retry = (
        failed_attempt < policy.max_attempts
        and (retryable_status or (http_error is None and retryable_kind))
    )
    if not can_retry:
        return RetryDecision(False, 0.0, kind, status)

    reason = kind
    if status == 429:
        reason = "rate_limited"
    elif http_error is not None and status in _RETRYABLE_4XX | set(range(500, 600)):
        reason = "http_5xx"
    backoff = _backoff(policy, reason)
    index = min(max(0, failed_attempt - 1), max(0, len(backoff) - 1))
    delay = backoff[index] if backoff else 1.0

    if http_error is not None and status in {429, 503}:
        retry_after = parse_retry_after(http_error.headers.get("Retry-After"))
        if retry_after is not None:
            delay = min(retry_after, policy.max_retry_after_s)

    if policy.jitter_ratio > 0 and delay > 0:
        import random

        scale = 1.0 + random.uniform(-policy.jitter_ratio, policy.jitter_ratio)
        delay = max(0.0, delay * scale)
    return RetryDecision(True, delay, reason, status)


class CloudGovernor:
    """同一 provider/model 键共享的并发与重试执行器。"""

    def __init__(
        self,
        key: str,
        policy: CloudPolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.key = key
        self.policy = policy or CloudPolicy()
        self._clock = clock
        self._semaphore = threading.BoundedSemaphore(
            max(1, int(self.policy.max_concurrency))
        )
        self._rate_lock = threading.Lock()
        self._next_allowed_at = 0.0
        self._rate_blocked_until = 0.0
        self._circuit_lock = threading.Lock()
        self._circuit_state = "closed"
        self._failure_streak = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False

    def circuit_state(self) -> str:
        """当前熔断状态：``closed``、``open`` 或 ``half_open``。"""
        with self._circuit_lock:
            self._refresh_circuit_locked()
            return self._circuit_state

    def _refresh_circuit_locked(self) -> None:
        if (
            self._circuit_state == "open"
            and self._opened_at is not None
            and self._clock() - self._opened_at >= float(self.policy.circuit_open_s)
        ):
            self._circuit_state = "half_open"

    def _before_call(self) -> None:
        if int(self.policy.circuit_failure_threshold) <= 0:
            return
        with self._circuit_lock:
            self._refresh_circuit_locked()
            if self._circuit_state == "open":
                assert self._opened_at is not None
                retry_after = float(self.policy.circuit_open_s) - (
                    self._clock() - self._opened_at
                )
                raise CloudCircuitOpenError(self.key, retry_after)
            if self._circuit_state == "half_open":
                if self._probe_in_flight:
                    raise CloudCircuitOpenError(
                        self.key, float(self.policy.circuit_open_s)
                    )
                self._probe_in_flight = True

    def _record_success(self) -> None:
        if int(self.policy.circuit_failure_threshold) <= 0:
            return
        with self._circuit_lock:
            self._circuit_state = "closed"
            self._failure_streak = 0
            self._opened_at = None
            self._probe_in_flight = False

    def _record_terminal_failure(self, decision: RetryDecision) -> None:
        threshold = int(self.policy.circuit_failure_threshold)
        if threshold <= 0:
            return
        outage = decision.reason in _CIRCUIT_FAILURE_REASONS
        with self._circuit_lock:
            was_probe = self._circuit_state == "half_open" and self._probe_in_flight
            self._probe_in_flight = False
            if not outage:
                # 4xx/参数/审核等应答证明服务可达，不能按服务商故障累计。
                self._circuit_state = "closed"
                self._failure_streak = 0
                self._opened_at = None
                return

            self._failure_streak += 1
            if (
                was_probe
                or self._circuit_state == "open"
                or self._failure_streak >= threshold
            ):
                self._circuit_state = "open"
                self._opened_at = self._clock()

    def _release_probe(self) -> None:
        with self._circuit_lock:
            if self._circuit_state == "half_open":
                self._probe_in_flight = False

    def note_rate_limit(self, retry_after_s: float) -> None:
        """429 后拉起进程内共享冷却，避免其他 worker 在退避结束时一起重试。"""
        delay = max(0.0, float(retry_after_s))
        if delay <= 0:
            return
        with self._rate_lock:
            resume_at = self._clock() + delay
            self._rate_blocked_until = max(self._rate_blocked_until, resume_at)
            self._next_allowed_at = max(self._next_allowed_at, resume_at)

    def _pace(self, sleep: Callable[[float], None]) -> None:
        qps = float(self.policy.qps)
        interval = 1.0 / qps if qps > 0 else 0.0
        with self._rate_lock:
            now = self._clock()
            wait_s = max(
                0.0,
                self._next_allowed_at - now,
                self._rate_blocked_until - now,
            )
            if interval > 0:
                self._next_allowed_at = max(now, self._next_allowed_at) + interval
            if self._rate_blocked_until <= now:
                self._rate_blocked_until = 0.0
        if wait_s > 0:
            sleep(wait_s)

    def execute(
        self,
        operation: Callable[[], T],
        *,
        cancel_event: threading.Event | None = None,
        sleep: Callable[[float], None] | None = None,
        on_retry: Callable[[RetryDecision, BaseException], None] | None = None,
    ) -> T:
        """执行一次远端操作；每次尝试单独申请并发许可，退避期间释放许可。"""
        wait = sleep or time.sleep
        self._before_call()
        last_exc: BaseException | None = None
        try:
            for attempt in range(1, max(1, self.policy.max_attempts) + 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise CloudCallCancelled("云端调用在发起前被取消")
                try:
                    with self._semaphore:
                        self._pace(wait)
                        result = operation()
                    self._record_success()
                    return result
                except Exception as exc:  # noqa: BLE001 - 需按统一分类决定重试或上抛
                    last_exc = exc
                    decision = retry_decision(exc, attempt, self.policy)
                    if not decision.should_retry:
                        self._record_terminal_failure(decision)
                        raise
                    if cancel_event is not None and cancel_event.is_set():
                        raise CloudCallCancelled("云端调用在重试等待前被取消") from exc
                    if decision.reason == "rate_limited":
                        self.note_rate_limit(decision.delay_s)
                    if on_retry is not None:
                        on_retry(decision, exc)
                    wait(decision.delay_s)
        except CloudCallCancelled:
            self._release_probe()
            raise
        assert last_exc is not None
        raise last_exc


_GOVERNOR_LOCK = threading.Lock()
_GOVERNORS: dict[str, CloudGovernor] = {}


def normalize_base_url(base_url: str) -> str:
    return str(base_url or "").strip().rstrip("/")


def governor_for(
    domain: str,
    provider: str,
    model: str,
    base_url: str = "",
    policy: CloudPolicy | None = None,
) -> CloudGovernor:
    """获取进程内共享治理器；同键首次创建时的 policy 生效。"""
    key = "|".join(
        (
            str(domain or "").strip(),
            str(provider or "").strip(),
            normalize_base_url(base_url),
            str(model or "").strip(),
        )
    )
    with _GOVERNOR_LOCK:
        governor = _GOVERNORS.get(key)
        if governor is None:
            governor = CloudGovernor(key, policy)
            _GOVERNORS[key] = governor
        return governor


def reset_governors() -> None:
    """测试隔离用：清空注册表。"""
    with _GOVERNOR_LOCK:
        _GOVERNORS.clear()
