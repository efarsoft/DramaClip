"""OpenAI 兼容 LLM 客户端（ADR-005）：stdlib urllib 实现，零第三方依赖。"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from dramaclip.engines import llm_trace
from dramaclip.engines.semantic import llm_budget
from dramaclip.infra import cloud_governor
from dramaclip.infra.openai_http import (
    auth_headers,
    chat_endpoint,
    json_body,
    read_error_body,
)
from dramaclip.infra.redaction import redact_secrets, redact_sensitive

_REQUEST_TIMEOUT_S = 60
_NET_RETRY_BACKOFF = (5.0, 15.0)  # 网络类失败短退避：抖动型故障两轮内多数自愈
#: 表长同时是终止阈值：前两档为实际等待，第 3 次可重试失败直接终止。
_429_BACKOFF = (30.0, 60.0, 120.0)
_MAX_RETRY_AFTER_S = 120.0
#: 默认输出预算。不给时网关默认值常只有几百～4096，长一点的 JSON 直接
#: finish_reason=length（2026-12-08 交叉解说第 1、2 条即此）。
#: 实测本机网关 8K/32K/64K 都接受（200 + finish_reason=stop），
#: 官方限制为 1..384K，故这里不再卡在 8K。
DEFAULT_MAX_TOKENS = 32768
#: 思考型模型的默认思考档。high 档 reasoning 可占 9k+ token，把预算吃空，
#: 正文 0 字；选题/剧本这类要「有内容落地」的调用都该从低档起步。
DEFAULT_REASONING_EFFORT = "low"

logger = logging.getLogger(__name__)


class _StreamUnavailable(Exception):
    """网关不支持 SSE 流（返回普通 JSON）或流全程无 content 帧的回退标记。"""


class _StreamTruncated(Exception):
    """流在对端闭合前结束：既没有 ``[DONE]``，也没有任何 ``finish_reason``。

    这时 pieces 里是半截内容——JSON 一定解析不出，但报「未返回有效 JSON」会把
    方向指错（看起来像模型不会写 JSON，其实是被掐断了）。必须重试。
    """


class LlmUnavailable(Exception):
    """LLM 未配置或不可达（调用方降级）。"""
    # 失败时可能带上的诊断面（无响应时为默认值）；类型在此声明，避免各点 setattr。
    raw_head: str = ""
    finish_reason: str | None = None
    status_code: int | None = None


class LlmContentBlocked(LlmUnavailable):
    """内容审核拒绝（区别于网络/限流/鉴权）：调用方可针对性降级而非烧重试。"""


class LlmQuotaExceeded(LlmUnavailable):
    """今日/总额度耗尽（PerDay 配额类 429）：重试必然再败，任务层应停批提示充值。"""


class LlmLengthExceeded(LlmUnavailable):
    """输出被 max_tokens 截断（finish_reason=length）：重试并抬高预算才可能完整。"""


class LlmContextOverflow(LlmUnavailable):
    """输入 prompt + 输出预算超过模型上下文：调用方应压缩输入后重试。"""


class LlmResponseFormatError(LlmUnavailable):
    """模型可达且已响应，但内容不是约定的结构化 JSON（寒暄/散文/字段无法解析）。

    仍是 ``LlmUnavailable`` 子类以兼容既有兜底捕获；调用方可据此与网络/限流/
    截断区分：格式问题退避等待无意义，应立即带格式纠错反馈重问或提示换模型。
    """

#: 云厂商内容审核拒绝的典型标识（错误体/消息关键词，小写匹配）
_CONTENT_BLOCKED_MARKERS = (
    "datainspectionfailed",
    "risk control",
    "riskcontrol",
    "content inspection",
    "content filter",
    "content management",
    "sensitive content",
    "内容审核",
    "敏感内容",
)


def is_content_blocked(message: str) -> bool:
    """错误文本是否命中内容审核类拒绝——调用方据此走降级而非重试。"""
    lowered = message.lower()
    return any(marker in lowered for marker in _CONTENT_BLOCKED_MARKERS)


def is_context_overflow(message: str) -> bool:
    """错误文本是否表示输入 + 输出预算超过模型上下文。"""
    lowered = message.lower()
    return any(
        marker in lowered
        for marker in (
            "longer than the context length",
            "context_length_exceeded",
            "maximum context length",
            "context length exceeded",
            "上下文超限",
            "超出上下文",
        )
    )


#: 429 响应体里的「今日/总额度耗尽」标识——这类重试必然再败，直接停批
_PERDAY_QUOTA_MARKERS = (
    "per day",
    "daily quota",
    "monthly quota",
    "insufficient quota",
    "额度不足",
    "余额不足",
    "quota exceeded",
)


def estimate_usage(prompt: str, completion: str) -> dict[str, Any]:
    """无用量帧时的字符估算（中文约 2 字符/token，粗到只够看量级）。

    显式标 estimated：估算值不能混进成本报表冒充账单。
    """
    prompt_tokens = max(1, len(prompt) // 2)
    completion_tokens = max(1, len(completion) // 2)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "estimated": True,
    }


def _normalize_usage(usage: Any) -> dict[str, Any] | None:
    """厂商 usage 字段归一成三个整数；形状不对就当没给。"""
    if not isinstance(usage, dict):
        return None
    try:
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        return None
    total = usage.get("total_tokens")
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": int(total) if isinstance(total, int) else prompt + completion,
        "estimated": False,
    }


def is_perday_quota(message: str) -> bool:
    """429 响应体是否为「今日/总额度耗尽」类——是则不重试直接停批提示充值。"""
    lowered = message.lower()
    return any(marker in lowered for marker in _PERDAY_QUOTA_MARKERS)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """错误体读数封顶：用户可见文案吃 600 字，分类判定同样够用。"""
    return read_error_body(exc, limit=600)


def _is_governor(detail: str) -> bool:
    """DeepSeek 的限流闸：短时间连发大请求时用 401 + ``governor`` 回来。

    这不是鉴权失败（同一把 key 的小请求此时仍然 200），当限流退避重试即可；
    当成鉴权错误立刻上抛，会让整批方案在几秒内连挂十条。
    """
    return "governor" in detail.lower()


def _retryable_http(code: int, detail: str) -> bool:
    """这个 HTTP 状态值不值得退避重试。

    429 限流、401+governor、5xx（含网关常用的空体 550、以及「连接被对端直接
    掐断」）都算瞬时故障；其余 4xx 是请求本身的问题，重试只会再错一遍。
    LLM 调用没有副作用，重试不会重复计费。
    """
    return code == 429 or _is_governor(detail) or 500 <= code < 600


def _http_retry_wait(
    exc: urllib.error.HTTPError, failure_count: int, backoff: tuple[float, ...]
) -> float:
    """限流/网关错误的等待秒数；厂商给了 Retry-After 时优先遵守并封顶。"""
    retry_after = cloud_governor.parse_retry_after(exc.headers.get("Retry-After"))
    if retry_after is not None:
        return min(retry_after, _MAX_RETRY_AFTER_S)
    if not backoff:
        return 0.0
    index = min(max(0, failure_count - 1), len(backoff) - 1)
    return backoff[index]


def _classify_http_error(exc: urllib.error.HTTPError) -> LlmUnavailable:
    """非 429 HTTP 错误分类：上下文超限、审核拒绝与普通请求失败分开。"""
    detail = redact_sensitive(_error_detail(exc))
    if is_context_overflow(detail):
        classified: LlmUnavailable = LlmContextOverflow(f"LLM 上下文超限: {detail}")
    elif is_content_blocked(detail):
        classified = LlmContentBlocked(f"LLM 内容审核拒绝: {detail}")
    else:
        classified = LlmUnavailable(f"LLM 请求失败: {exc.code} {detail}")
    # 状态码留给「可选参数被拒后剥离重试」判定：只对 400/422 的请求体错误自愈，
    # 401/429/5xx 各有自己的退避或上抛路径，不许被参数剥离逻辑吞掉。
    classified.status_code = exc.code
    return classified


#: 思考控制字段是各家私有方言：网关否了其中一个，同组其它命名大概率也不认，
#: 一次剥净，避免「删一个 → 再 400 删一个」的多轮往返。
_THINKING_PARAM_KEYS = ("reasoning_effort", "thinking", "enable_thinking")
#: 采样字段同样是「可选支持」：个别推理模型固定温度、不接受调用方传值。
_OPTIONAL_SAMPLING_KEYS = (
    "temperature",
    "top_p",
    "presence_penalty",
    "frequency_penalty",
)
#: 「字段不被接受」的错误措辞。值超范围（如 temperature=9）不在此列——那类错误
#: 不要求字段名命中之外的未知参数措辞，保守起见不做剥离，避免掩盖真正的配置问题。
_UNSUPPORTED_PARAM_MARKERS = (
    "unsupported",
    "unrecognized",
    "unknown parameter",
    "unknown argument",
    "unknown field",
    "unexpected field",
    "unexpected argument",
    "unexpected keyword",
    "extra fields",
    "extra_forbidden",
    "additional propert",
    "not supported",
    "not permitted",
    "not allowed",
    "不支持",
    "无法识别",
    "未知参数",
    "未知字段",
    "多余的参数",
    "不允许的参数",
)


def _rejected_optional_params(message: str, payload: dict[str, Any]) -> list[str]:
    """从 400/422 错误体判断哪些**自动注入的可选参数**该剥离重试。

    双条件：错误体既要带「不支持/未知/多余」措辞，又要点名某个当前请求里确实
    存在的可删字段。只说「请求非法」而不点名时不猜，避免把模型名、鉴权、上下文
    等其它 400 误当成参数兼容问题。核心字段（model/messages/max_tokens）永不在
    剥离名单里。
    """
    text = message.lower()
    if not any(marker in text for marker in _UNSUPPORTED_PARAM_MARKERS):
        return []
    present = set(payload)
    dropped: list[str] = []
    if any(key in text for key in _THINKING_PARAM_KEYS):
        dropped.extend(key for key in _THINKING_PARAM_KEYS if key in present)
    for key in _OPTIONAL_SAMPLING_KEYS:
        if key in text and key in present and key not in dropped:
            dropped.append(key)
    return dropped


@dataclass(frozen=True)
class LlmConfig:
    base_url: str
    api_key: str
    model: str

    @classmethod
    def from_settings(cls, settings: dict[str, str]) -> LlmConfig:
        return cls(
            base_url=str(settings.get("llm.base_url", "")).strip().rstrip("/"),
            api_key=str(settings.get("llm.api_key", "")).strip(),
            model=str(settings.get("llm.model", "")).strip(),
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url) and bool(self.model)


UNCONFIGURED_HINT = "LLM 未配置（需要 base_url 与 model）"
# 指引句只有一个家：各调用点自带文案时，六句话有六种句式，改一处漏五处。
_UNCONFIGURED_COPY = "LLM 未配置：{site}由模型产出，请先在「引擎」页配置文本模型"


def is_configured(settings: dict[str, str]) -> bool:
    """降级调用点用的判定：它们返回兜底值而不是抛，所以判定必须留在自己手里。"""
    return LlmConfig.from_settings(settings).configured


def client_for(
    settings: dict[str, str],
    *,
    min_timeout_s: float = _REQUEST_TIMEOUT_S,
    site: str | None = None,
    retry: bool = True,
) -> LlmClient:
    """文本 LLM 客户端的唯一构造入口，未配置即抛 `LlmUnavailable`。

    `retry=False`：失败当场抛，不退避重试。给「测试连接」这类交互式调用用——
    用户在等这一下，退避 5+15 秒只是在拖（2026-11-26 实测连不上要 26 秒才报）。

    `site` 是这件产物的名字（如「取材角度」），报给用户时说明少了它什么产出不了；
    上游已用 `is_configured` 拦住的防御性调用可以不填。

    超时 = `max(llm.timeout_s, min_timeout_s)`：界面那个键是端点慢容忍，`min_timeout_s`
    是本调用点自量的最短读完时间，两边只能抬高、谁也不许压低别人。`llm.timeout_s`
    **只在本函数读**，第二处读点就是第二处真相。
    """
    config = LlmConfig.from_settings(settings)
    if not config.configured:
        raise LlmUnavailable(
            _UNCONFIGURED_COPY.format(site=site) if site else UNCONFIGURED_HINT
        )
    raw = str(settings.get("llm.timeout_s") or "").strip()
    try:
        # 0/负数这类误填也按下限：造一个立刻超时的客户端比不造更难查。
        configured_timeout = float(raw) if raw else min_timeout_s
    except ValueError:
        logger.warning("llm.timeout_s=%r 不是数字，按本点下限 %ss", raw, min_timeout_s)
        configured_timeout = min_timeout_s
    return LlmClient(
        config, timeout_s=max(min_timeout_s, configured_timeout), retry=retry
    )


def client_or_none(
    settings: dict[str, str], *, min_timeout_s: float = _REQUEST_TIMEOUT_S
) -> LlmClient | None:
    """降级调用点的构造入口：未配置返回 None，而不是抛（它们有兜底产物）。"""
    if not is_configured(settings):
        return None
    return client_for(settings, min_timeout_s=min_timeout_s)


class LlmClient:
    def __init__(
        self, config: LlmConfig, timeout_s: float = _REQUEST_TIMEOUT_S, *, retry: bool = True
    ) -> None:
        self._config = config
        self._timeout_s = timeout_s
        # 最近一次往返的厂商用量（流式用量帧 / 非流式 body["usage"]）；无则 None。
        self._last_usage: dict[str, Any] | None = None
        # 最近一次往返的结束原因（流式/非流式的 finish_reason）：length 即被截断。
        self._last_finish_reason: str | None = None
        # 退避表按实例存：长任务照旧两三轮自愈，交互式调用当场认输。
        self._net_backoff = _NET_RETRY_BACKOFF if retry else ()
        self._rate_backoff = tuple(_429_BACKOFF) if retry else ()
        # 端点形态在构造期定一次：裸域名补 /v1 的容忍口径见 infra.chat_endpoint
        self._chat_url = chat_endpoint(config.base_url)

    @property
    def model(self) -> str:
        return self._config.model

    def chat_json(
        self,
        system: str,
        user: str,
        temperature: float | None = None,
        *,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        thinking_disabled: bool = False,
    ) -> dict[str, Any] | list[Any]:
        if not self._config.configured:
            raise LlmUnavailable(UNCONFIGURED_HINT)
        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            # 创意链路（剧本/逐槽填词/标题/金句）走 0.75，其余默认 0.3 保稳。
            "temperature": temperature if temperature is not None else 0.3,
        }
        # 不给预算时网关默认值往往只有几百～4096：一条角度都写不完就
        # finish_reason=length（2026-12-08 实锤）。默认抬到 8192。
        payload["max_tokens"] = int(
            max_tokens if max_tokens is not None else DEFAULT_MAX_TOKENS
        )
        # 思考型模型（deepseek-flash / v3.2）默认高档思考，reasoning 会把整个
        # 预算吃光、正文 0 字（实测 8192 预算下 high 思考占 9809 token）。
        # 默认降到低档，让预算留给正文；调用方要长思考可显式传 high。
        if thinking_disabled:
            # 关思考与 reasoning_effort 同时出现会被网关判成非法组合，
            # 直接 401 Authentication Fails (governor)（2026-12-08 实测）。
            payload["thinking"] = {"type": "disabled"}
        else:
            effort = (
                reasoning_effort
                if reasoning_effort is not None
                else DEFAULT_REASONING_EFFORT
            )
            if effort:
                payload["reasoning_effort"] = effort
        self._last_usage = None
        self._last_finish_reason = None
        llm_trace.stamp_prompt(system)
        content = self._post_with_param_fallback(payload)
        # 先记用量再解析：JSON 解析失败也已消耗供应商 token，账必须留下。
        llm_trace.record_usage(
            _normalize_usage(self._last_usage)
            or estimate_usage(system + "\n" + user, content)
        )
        return parse_json_blob(content, finish_reason=self._last_finish_reason)

    def _post_with_param_fallback(self, payload: dict[str, Any]) -> str:
        """网关拒绝我们自动注入的可选参数时，按名剥离后重试（思考/非思考通吃）。

        思考控制是各家私有方言（``reasoning_effort`` / ``thinking`` /
        ``enable_thinking``），严格的 OpenAI 兼容端点（Ollama、LM Studio、部分
        代理）会对未知字段直接 400。这些字段不是产物本身：被拒就删掉、用网关
        默认值重试，而不是让整条文案任务失败。每轮至少删掉一个字段，不会死循环。
        上下文超限、内容审核、额度耗尽等错误各有分类，不在此吞。
        """
        while True:
            try:
                return self._post(payload)
            except (LlmContextOverflow, LlmContentBlocked, LlmQuotaExceeded):
                raise
            except LlmUnavailable as exc:
                status = getattr(exc, "status_code", None)
                dropped = _rejected_optional_params(str(exc), payload)
                if status not in (400, 422) or not dropped:
                    raise
                for key in dropped:
                    payload.pop(key, None)
                logger.info("LLM 网关不接受可选参数 %s，已剥离后重试", dropped)

    def ping(self) -> float:
        start = time.monotonic()
        self._post({
            "model": self._config.model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        })
        return time.monotonic() - start

    def _post(self, payload: dict) -> str:  # type: ignore[type-arg]
        headers = auth_headers(self._config.api_key)
        # 流式优先（第一梯队②）：SSE 边生成边读——socket 超时语义从「整包最长
        # 等待」变成「两行之间最长等待」，长思考/长文案的静默连接不再被网关
        # 从中间掐断（urlopen timeout 在两次 read 间自动重置）。空产物自动
        # 回退非流式：不支持 stream 的网关返回普通 JSON，旧路径原样兼容。
        try:
            return self._stream_chat(headers, payload)
        except _StreamUnavailable:
            body_bytes = json_body(payload)
            body = self._urlopen_with_429_backoff(headers, body_bytes)
            usage = body.get("usage")
            self._last_usage = usage if isinstance(usage, dict) else None
            try:
                choice = body["choices"][0]
                finish = choice.get("finish_reason")
                self._last_finish_reason = str(finish) if finish else None
                # 思考型网关把推理放在 message.reasoning_content/reasoning，正文仍在
                # content——这里只取 content，思考过程天然不进成稿。content 为 null
                # （纯推理帧/空回答）时返回空串，不能 str(None) 把 "None" 当正文。
                content = choice["message"].get("content")
                return content if isinstance(content, str) else ""
            except (KeyError, IndexError, TypeError, AttributeError) as exc:
                raise LlmUnavailable(f"LLM 响应格式异常: {redact_sensitive(str(exc))}") from exc

    def _stream_chat(
        self, headers: dict[str, str], payload: dict[str, Any]
    ) -> str:
        """SSE 流式聚合（429 长退避 + 网络短退避与非流式同款分类）。"""
        net_failures = 0
        rate_failures = 0
        wait: float = 0.0
        while True:
            body_bytes = json_body({**payload, "stream": True})
            req = urllib.request.Request(
                self._chat_url,
                data=body_bytes,
                headers={**headers, "Accept": "text/event-stream"},
                method="POST",
            )
            timeout = llm_budget.check_and_timeout(self._timeout_s)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return self._read_sse(resp)
            except urllib.error.HTTPError as exc:
                detail = redact_sensitive(_error_detail(exc))
                if not _retryable_http(exc.code, detail):
                    raise _classify_http_error(exc) from exc
                # PerDay 配额类不重试（重试必然再败）：读体判「额度耗尽」标识
                # → 直接抛 LlmQuotaExceeded，任务层停批提示充值（第二梯队①）。
                if is_perday_quota(detail):
                    raise LlmQuotaExceeded(
                        f"LLM 额度耗尽（充值后重跑）：{detail}"
                    ) from exc
                rate_failures += 1
                if rate_failures >= len(self._rate_backoff):
                    # 不重试的客户端第一次 429 就到这：说「重试耗尽」是假话
                    tail = "重试耗尽" if self._rate_backoff else "限流"
                    raise LlmUnavailable(f"LLM 请求失败: {exc.code} {tail}") from exc
                wait = _http_retry_wait(exc, rate_failures, self._rate_backoff)
                logger.warning(
                    "LLM %s 限流（%s），%.0fs 后重试 (%d/%d)",
                    exc.code,
                    "governor" if _is_governor(detail) else "rate",
                    wait, rate_failures, len(self._rate_backoff),
                )
                time.sleep(wait)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                net_failures += 1
                if net_failures > len(self._net_backoff):
                    raise LlmUnavailable(redact_sensitive(f"LLM 请求失败: {exc}")) from exc
                wait = self._net_backoff[net_failures - 1]
                logger.warning(
                    "LLM 网络类失败（%s），%.0fs 后重试 (%d/%d)",
                    redact_secrets(str(exc)), wait, net_failures, len(self._net_backoff),
                )
                time.sleep(wait)
            except _StreamTruncated as exc:
                net_failures += 1
                if net_failures > len(self._net_backoff):
                    raise LlmUnavailable(
                        "LLM 流被提前掐断（没收到结束标记，回复不完整）"
                    ) from exc
                wait = self._net_backoff[net_failures - 1]
                logger.warning(
                    "LLM 流被提前掐断，%.0fs 后重试 (%d/%d)",
                    wait, net_failures, len(self._net_backoff),
                )
                time.sleep(wait)
            except _StreamUnavailable:
                raise  # 网关不支持流：交给 _post 回退非流式，不计失败账

    def _read_sse(self, resp: Any) -> str:
        """消费 SSE 响应体，聚合 delta.content；空产物抛回退标记。"""
        pieces: list[str] = []
        saw_data = False
        saw_done = False
        saw_finish = False
        for raw_line in resp:
            line = raw_line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                saw_done = True
                break
            saw_data = True
            try:
                obj = json.loads(data)
            except ValueError:
                continue  # 坏行跳过：SSE 心跳/注释行不是致命错误
            if isinstance(obj.get("error"), dict):
                message = redact_sensitive(str(obj['error'].get('message') or obj['error']))
                if is_context_overflow(message):
                    raise LlmContextOverflow(f"LLM 上下文超限: {message}")
                raise LlmUnavailable(f"LLM 流式响应报错: {message}")
            # 用量帧不在 choices 里（OpenAI 兼容流末块），先收再跳过 delta 解析。
            usage = obj.get("usage")
            if isinstance(usage, dict):
                self._last_usage = usage
            try:
                choice = obj["choices"][0]
            except (KeyError, IndexError, TypeError, AttributeError):
                continue  # 无 choices 的帧（用量帧/keep-alive）跳过
            finish = choice.get("finish_reason")
            if finish:
                # 流式结束原因：length = 被 max_tokens 截断，content_filter = 被审核截断。
                self._last_finish_reason = str(finish)
                saw_finish = True
            try:
                # 只聚合正文 content；思考流的 reasoning_content/reasoning 帧被忽略，
                # 不会混进成稿。部分网关把 <think> 块写进 content，由解析前剥离兜底。
                delta = choice["delta"].get("content")
            except (KeyError, TypeError, AttributeError):
                continue  # 无 delta 的帧（角色帧/用量帧/keep-alive）跳过
            if delta:
                pieces.append(str(delta))
        if not pieces:
            # 全程无 content 帧两种可能：网关忽略 stream 返回了普通 JSON（首块
            # 不带 data: 前缀），或确实空回答——都回退非流式路径裁决。
            if not saw_data:
                raise _StreamUnavailable()
            raise _StreamUnavailable()
        # 有正文却没有任何收尾（既无 [DONE] 也无 finish_reason）：对端中途掐断，
        # 手里这份是半截，直接当成品会让 JSON 解析报「未返回有效 JSON」——把
        # 网络故障误诊成模型不会写 JSON。正常网关至少给其中一个。
        if not saw_done and not saw_finish:
            raise _StreamTruncated()
        return "".join(pieces)

    def _urlopen_with_429_backoff(
        self, headers: dict[str, str], data: bytes
    ) -> dict[str, Any]:
        """非流式底座（网络类失败短退避重试后才认输——一次抖动不该炸整条任务）。

        非 429 的 HTTP 错误（鉴权/参数/模型名）仍立即上抛：那类重试没有意义。
        """
        net_failures = 0
        rate_failures = 0
        wait: float = 0.0
        while True:
            req = urllib.request.Request(
                self._chat_url,
                data=data,
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(
                    req, timeout=llm_budget.check_and_timeout(self._timeout_s)
                ) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                    return dict(raw)
            except urllib.error.HTTPError as exc:
                detail = redact_sensitive(_error_detail(exc))
                if not _retryable_http(exc.code, detail):
                    raise _classify_http_error(exc) from exc
                if is_perday_quota(detail):
                    raise LlmQuotaExceeded(f"LLM 额度耗尽（充值后重跑）：{detail}") from exc
                rate_failures += 1
                if rate_failures >= len(self._rate_backoff):
                    # 不重试的客户端第一次 429 就到这：说「重试耗尽」是假话
                    tail = "重试耗尽" if self._rate_backoff else "限流"
                    raise LlmUnavailable(f"LLM 请求失败: {exc.code} {tail}") from exc
                wait = _http_retry_wait(exc, rate_failures, self._rate_backoff)
                logger.warning(
                    "LLM %s 限流（%s），%.0fs 后重试 (%d/%d)",
                    exc.code,
                    "governor" if _is_governor(detail) else "rate",
                    wait, rate_failures, len(self._rate_backoff),
                )
                time.sleep(wait)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                net_failures += 1
                if net_failures > len(self._net_backoff):
                    raise LlmUnavailable(redact_sensitive(f"LLM 请求失败: {exc}")) from exc
                wait = self._net_backoff[net_failures - 1]
                logger.warning(
                    "LLM 网络类失败（%s），%.0fs 后重试 (%d/%d)",
                    redact_secrets(str(exc)), wait, net_failures, len(self._net_backoff),
                )
                time.sleep(wait)


def _strip_reasoning_blocks(text: str) -> str:
    """reasoning 模型把推理过程包在 <think> 块里输出：块内常含花括号样本，
    嵌入式 JSON 提取会捞到推理残渣而非正文——解析前整块清除（含未闭合块）。"""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"<think>.*\Z", "", text, flags=re.DOTALL)
    return text.replace("</think>", "")


def parse_json_blob(
    content: str, *, finish_reason: str | None = None
) -> dict[str, Any] | list[Any]:
    text = _strip_reasoning_blocks(content.strip())
    # 报错要带上模型到底吐了什么：只写「未返回有效 JSON」的账，
    # 事后翻 trace 只知道失败、不知道为什么（截断/寒暄/被审核替换都长这样）。
    # 500 字比 120 字多留一段上下文；finish_reason 决定它是截断还是审核替换。
    head = redact_sensitive(" ".join(text.split())[:500])
    if finish_reason == "length":
        exc: LlmUnavailable = LlmLengthExceeded(
            f"LLM 输出被截断（finish_reason=length；输出开头：{head or '空响应'}）"
        )
        exc.raw_head = head
        exc.finish_reason = finish_reason
        raise exc
    if finish_reason in ("content_filter", "sensitive"):
        blocked = LlmContentBlocked(
            f"LLM 输出被审核截断（finish_reason={finish_reason}；输出开头：{head or '空响应'}）"
        )
        blocked.raw_head = head
        blocked.finish_reason = finish_reason
        raise blocked
    for candidate in _json_candidates(text):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, (dict, list)):
            return parsed
    exc = LlmResponseFormatError(
        f"LLM 未返回有效 JSON（输出开头：{head or '空响应'}）"
    )
    exc.raw_head = head
    exc.finish_reason = finish_reason
    raise exc


def _json_candidates(text: str) -> list[str]:
    candidates = [text]
    fence_start = text.find("```")
    if fence_start >= 0:
        body = text[fence_start:].lstrip("`")
        if body[:4].lower() == "json":
            body = body[4:]
        fence_end = body.find("```")
        if fence_end >= 0:
            candidates.append(body[:fence_end].strip())
    first_obj = text.find("{")
    first_arr = text.find("[")
    starts = [pos for pos in (first_obj, first_arr) if pos >= 0]
    if starts:
        start = min(starts)
        closer = "}" if text[start] == "{" else "]"
        end = text.rfind(closer)
        if end > start:
            candidates.append(text[start : end + 1])
    # 轻修复只加一条「去尾逗号」：`,}` / `,]` 是 LLM 的头号手滑，删掉就能解析。
    # 不做括号配平/补引号——那是替模型重写响应。原候选在前，严格 JSON 优先。
    candidates.extend(
        stripped
        for stripped in (_strip_trailing_commas(c) for c in list(candidates))
        if stripped not in candidates
    )
    return candidates


def _strip_trailing_commas(text: str) -> str:
    """删除紧邻 `}`/`]` 之前的逗号（跳过其间空白）。字符串字面量内的逗号不动。"""
    out: list[str] = []
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            out.append(char)
            continue
        if in_string:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            out.append(char)
            continue
        if char == '"':
            in_string = True
            out.append(char)
            continue
        if char == ",":
            rest = text[index + 1 :].lstrip()
            if rest[:1] in ("}", "]"):
                continue  # 尾逗号：丢弃
        out.append(char)
    return "".join(out)
