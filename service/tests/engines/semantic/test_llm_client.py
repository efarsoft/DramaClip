"""文本 LLM 客户端的唯一构造入口：超时真相与源面门禁。

缺陷背景：`llm.timeout_s` 是界面上能设的端点慢容忍，改造前 ~12 处构造只有 4 处读它，
用户填大之后照旧 60s 读超时，看上去像端点坏了。这里把「一个含义一个读点」升级成门禁。
"""

from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.semantic import llm_client

_PACKAGE_ROOT = Path(llm_client.__file__).resolve().parent.parent.parent
_FACTORY = "engines/semantic/llm_client.py"
# 键表里的登记不是「读」——config.DEFAULTS 是设置键的真相源，必须允许出现字面键名。
_KEY_TABLE = "infra/config.py"

_CONFIGURED = {"llm.base_url": "https://x/v1", "llm.api_key": "k", "llm.model": "m"}


def _timeout(client: Any) -> float:
    return float(client._timeout_s)  # noqa: SLF001 - 同包测试边界


def test_client_for_honors_llm_timeout_setting() -> None:
    """设置 240 覆盖 60s 下限：这是这条设置存在的唯一理由。"""
    settings = {**_CONFIGURED, "llm.timeout_s": "240"}
    assert _timeout(llm_client.client_for(settings, min_timeout_s=60.0)) == 240.0


def test_client_for_never_drops_below_the_site_floor() -> None:
    """设置比本点下限小不许把成稿的 600s 砍短：成稿实测可达 100s+，砍了就整条报废。"""
    settings = {**_CONFIGURED, "llm.timeout_s": "60"}
    assert _timeout(llm_client.client_for(settings, min_timeout_s=600.0)) == 600.0
    assert _timeout(llm_client.client_for(_CONFIGURED, min_timeout_s=600.0)) == 600.0


def test_client_for_falls_back_when_timeout_setting_unusable() -> None:
    """设置框是自由文本：空/乱填/0/负数一律回落到本点下限，构造本身不许炸。"""
    for value in ("", "abc", "0", "-5"):
        settings = {**_CONFIGURED, "llm.timeout_s": value}
        assert _timeout(llm_client.client_for(settings, min_timeout_s=90.0)) == 90.0, value


def test_client_for_accepts_local_endpoint_without_api_key() -> None:
    """Ollama / LM Studio 没有密钥也算配置齐全——工厂不得偷偷替 `configured` 加 key 条件。"""
    settings = {"llm.base_url": "http://127.0.0.1:11434/v1", "llm.model": "qwen3"}
    client = llm_client.client_for(settings, site="取材角度")
    assert client._config.configured  # noqa: SLF001


def test_site_names_the_product_that_is_missing() -> None:
    """未配置文案由工厂按 `site` 拼：六处各写一句是六份句式，改一处漏五处。"""
    from dramaclip.engines.semantic.llm_client import LlmUnavailable

    with pytest.raises(LlmUnavailable, match=r"取材角度由模型产出.*「引擎」页配置文本模型"):
        llm_client.client_for({"llm.base_url": "", "llm.model": ""}, site="取材角度")


def test_a_real_site_names_its_own_product() -> None:
    """真站点报的是自己那件产物：标题没配模型时，用户看到的不该是通用提示。"""
    from dramaclip.engines.narration import titles
    from dramaclip.engines.semantic.llm_client import LlmUnavailable

    with pytest.raises(LlmUnavailable, match="候选标题由模型产出"):
        titles.generate({"narration_texts": [{"id": "n1", "text": "台词"}]}, {})


def test_llm_timeout_setting_has_a_single_reader() -> None:
    """`llm.timeout_s` 只许在工厂读——第二处读点就是第二处真相，且必然漏掉新调用点。"""
    pattern = re.compile(r"""["']llm\.timeout_s["']""")
    offenders = _scan(pattern, {"infra/config.py"})
    assert offenders == [], "llm.timeout_s 出现多处读点：" + "; ".join(offenders)


def test_llm_client_constructed_only_by_the_factory() -> None:
    """包内除工厂外不得出现 `LlmClient(...)`：绕过工厂的构造天生不吃界面设置。"""
    pattern = re.compile(r"\bLlmClient\(")
    offenders = _scan(pattern, set())
    assert offenders == [], "工厂之外还有 LlmClient 构造点：" + "; ".join(offenders)


def test_unconfigured_copy_has_a_single_home() -> None:
    """「请先在「引擎」页配置文本模型」只许写在工厂里：各点自带文案必然句式漂移。"""
    pattern = re.compile(r"unconfigured_message|配置文本模型")
    offenders = _scan(pattern, set())
    assert offenders == [], "工厂之外还有未配置文案：" + "; ".join(offenders)


def test_client_or_none_degrades_instead_of_raising() -> None:
    """降级调用点要的契约：未配置给 None（它们有兜底产物），配了仍走同一个工厂。"""
    assert llm_client.client_or_none({}) is None
    client = llm_client.client_or_none(_CONFIGURED, min_timeout_s=120.0)
    assert client is not None and _timeout(client) == 120.0


def test_a_real_site_honors_the_setting_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    """钉住原始缺陷本身：界面把 `llm.timeout_s` 调到 900，标题这一跳的真客户端必须拿到 900。

    门禁只保证「读点只有一个」，这条保证「各点真的走工厂」——拦在类级 `chat_json`，
    断言落在真 `LlmClient` 上而不是替身。改造前这里读到的是写死的 120。
    """
    from dramaclip.engines.narration import titles
    from dramaclip.engines.semantic.llm_client import LlmClient

    seen: dict[str, float] = {}

    def _fake_chat(self: LlmClient, _system: str, _user: str, **_k: Any) -> Any:
        seen["timeout_s"] = float(self._timeout_s)  # noqa: SLF001
        return {"titles": ["他一句话，全场安静"], "caption": "发布文案", "tags": ["爽剧"]}

    monkeypatch.setattr(LlmClient, "chat_json", _fake_chat)
    settings = {**_CONFIGURED, "llm.timeout_s": "900"}
    result = titles.generate({"narration_texts": [{"id": "n1", "text": "台词"}]}, settings)
    assert result["titles"][0]["text"] == "他一句话，全场安静"
    assert seen["timeout_s"] == 900.0


def _scan(pattern: re.Pattern[str], allowed: set[str]) -> list[str]:
    hits: list[str] = []
    for source in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = source.relative_to(_PACKAGE_ROOT).as_posix()
        if relative == _FACTORY or relative in allowed:
            continue
        for lineno, line in enumerate(
            source.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if pattern.search(line):
                hits.append(f"{relative}:{lineno} {line.strip()}")
    return hits


# ── 退避表按实例：长任务自愈，交互式当场认输 ──────────────────────────────


def _patch_transport(monkeypatch: pytest.MonkeyPatch, fail: Any) -> list[float]:
    """把 urlopen 换成必定失败的桩、把 sleep 换成记账；返回 sleep 记下的秒数。"""
    sleeps: list[float] = []
    monkeypatch.setattr(urllib.request, "urlopen", fail)
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)
    return sleeps


def _refused(attempts: list[int]) -> Any:
    def fail(*_a: Any, **_k: Any) -> Any:
        attempts.append(1)
        raise urllib.error.URLError("[Errno 111] Connection refused")

    return fail


def _rate_limited(calls: list[int]) -> Any:
    def fail(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        raise urllib.error.HTTPError(
            "https://x/v1/chat/completions", 429, "Too Many Requests", {}, io.BytesIO(b"slow down")
        )

    return fail


def test_default_client_backs_off_then_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """长任务的默认：网络类失败短退避两轮（5s、15s）后才认输——一次抖动不该炸整条任务。"""
    attempts: list[int] = []
    sleeps = _patch_transport(monkeypatch, _refused(attempts))
    with pytest.raises(llm_client.LlmUnavailable, match="Connection refused"):
        llm_client.client_for(_CONFIGURED).ping()
    assert sleeps == [5.0, 15.0]
    assert len(attempts) == 3


def test_default_client_waits_out_rate_limit_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    sleeps = _patch_transport(monkeypatch, _rate_limited(calls))
    with pytest.raises(llm_client.LlmUnavailable, match="429 重试耗尽"):
        llm_client.client_for(_CONFIGURED).ping()
    assert sleeps == [30, 60]


def test_no_retry_client_fails_on_first_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """交互式调用（retry=False）：连不上当场报。此前「测试连接」要白等 21~26 秒。"""
    attempts: list[int] = []
    sleeps = _patch_transport(monkeypatch, _refused(attempts))
    with pytest.raises(llm_client.LlmUnavailable, match="Connection refused"):
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    assert attempts == [1]
    assert sleeps == []


def test_no_retry_client_reports_rate_limit_without_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    sleeps = _patch_transport(monkeypatch, _rate_limited(calls))
    with pytest.raises(llm_client.LlmUnavailable, match="429 限流"):
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    assert calls == [1]
    assert sleeps == [], "没重试却报「重试耗尽」是说谎：文案与行为必须一致"


def test_context_length_http_400_has_its_own_class() -> None:
    body = io.BytesIO(
        b'{"error":{"message":"the prompt is longer than the context length '
        b'currently available to the model"}}'
    )
    exc = urllib.error.HTTPError(
        "https://x/v1/chat/completions", 400, "Bad Request", {}, body
    )
    classified = llm_client._classify_http_error(exc)
    assert isinstance(classified, llm_client.LlmContextOverflow)
    assert "上下文超限" in str(classified)


def _governor_blocked(calls: list[int], body: bytes = b"") -> Any:
    payload = body or (
        b'{"error":{"message":"Authentication Fails (governor)","code":"authentication_error"}}'
    )

    def fail(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        raise urllib.error.HTTPError(
            "https://x/v1/chat/completions", 401, "Unauthorized", {}, io.BytesIO(payload)
        )

    return fail


def test_governor_401_is_waited_out_like_a_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DeepSeek 连发大请求时用 401 + governor 回来：同一把 key 的小请求仍是 200。

    当成鉴权失败立刻上抛，整批方案会在几秒内连挂十条（2026-12-08 现场）。
    """
    calls: list[int] = []
    sleeps = _patch_transport(monkeypatch, _governor_blocked(calls))
    with pytest.raises(llm_client.LlmUnavailable, match="401 重试耗尽"):
        llm_client.client_for(_CONFIGURED).ping()
    assert sleeps == [30, 60], "governor 是限流不是鉴权：要按 429 的退避表等"
    assert len(calls) == 3


def test_plain_401_still_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有 governor 标识的 401 是真鉴权错误：一次就够，别白等 30 秒。"""
    calls: list[int] = []
    sleeps = _patch_transport(monkeypatch, _governor_blocked(calls, b'{"error":"bad key"}'))
    with pytest.raises(llm_client.LlmUnavailable, match="401"):
        llm_client.client_for(_CONFIGURED).ping()
    assert calls == [1]
    assert sleeps == []


class _JsonResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _JsonResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._raw


def test_retry_after_overrides_fixed_llm_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    client = llm_client.client_for(_CONFIGURED)
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(_request: object, timeout: float | None = None) -> _JsonResponse:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            headers = Message()
            headers["Retry-After"] = "1"
            raise urllib.error.HTTPError(
                "https://x/v1/chat/completions",
                429,
                "rate limited",
                headers,
                io.BytesIO(b"slow down"),
            )
        return _JsonResponse({"ok": True})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)

    body = client._urlopen_with_429_backoff({}, b"{}")  # noqa: SLF001

    assert body == {"ok": True}
    assert attempts == 2
    assert sleeps == [1.0]


def test_retry_after_is_capped_for_long_server_values() -> None:
    headers = Message()
    headers["Retry-After"] = "999"
    exc = urllib.error.HTTPError(
        "https://x/v1/chat/completions", 503, "unavailable", headers, io.BytesIO(b"")
    )

    wait = llm_client._http_retry_wait(exc, 1, (30.0, 60.0))  # noqa: SLF001

    assert wait == llm_client._MAX_RETRY_AFTER_S


def test_daily_quota_429_fails_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    sleeps: list[float] = []

    def fake_urlopen(_request: object, timeout: float | None = None) -> Any:
        calls.append(1)
        body = json.dumps(
            {"error": {"message": "PerDay quota exceeded, please recharge"}}
        ).encode("utf-8")
        raise urllib.error.HTTPError(
            "https://x/v1/chat/completions",
            429,
            "quota",
            {},
            io.BytesIO(body),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)

    with pytest.raises(llm_client.LlmQuotaExceeded, match="额度耗尽"):
        llm_client.client_for(_CONFIGURED)._urlopen_with_429_backoff(  # noqa: SLF001
            {}, b"{}"
        )

    assert calls == [1]
    assert sleeps == []


# ── 流式收尾：没有结束标记的半截不能当成品 ──────────────────────────────


def _sse_lines(*chunks: str) -> Any:
    return iter([f"data: {chunk}\n".encode() for chunk in chunks])


def test_stream_without_end_marker_is_truncated() -> None:
    """对端中途掐断时只有正文、既无 [DONE] 也无 finish_reason。

    不判截断就会把半截当成品交给 JSON 解析，报「未返回有效 JSON」——把网络
    故障误诊成「模型不会写 JSON」，方向全错（2026-12-08 现场 8 个模式全栽在这）。
    """
    client = llm_client.client_for(_CONFIGURED)
    body = _sse_lines(
        '{"choices":[{"delta":{"content":"{\\"angles\\":["}}]}',
        '{"choices":[{"delta":{"content":"{\\"name\\":\\"x\\""}}]}',
    )
    with pytest.raises(llm_client._StreamTruncated):
        client._read_sse(body)


def test_stream_with_done_marker_is_complete() -> None:
    client = llm_client.client_for(_CONFIGURED)
    body = _sse_lines('{"choices":[{"delta":{"content":"ok"}}]}', "[DONE]")
    assert client._read_sse(body) == "ok"


def test_stream_with_finish_reason_is_complete_without_done() -> None:
    """不少网关只给 finish_reason、不给 [DONE]：那是完整收尾，不能误判截断。"""
    client = llm_client.client_for(_CONFIGURED)
    body = _sse_lines('{"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}')
    assert client._read_sse(body) == "ok"


def test_truncated_stream_is_retried_then_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """截断按网络类退避重试；两轮仍断才认输，文案要说清白截断。"""
    sleeps: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", sleeps.append)

    class _Resp:
        def __init__(self) -> None:
            self._lines = iter([b'data: {"choices":[{"delta":{"content":"half"}}]}\n'])

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *_a: Any) -> bool:
            return False

        def __iter__(self) -> Any:
            return self._lines

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _Resp())
    with pytest.raises(llm_client.LlmUnavailable, match="提前掐断"):
        llm_client.client_for(_CONFIGURED).ping()
    assert sleeps == [5.0, 15.0]


def test_http_error_detail_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-abcdef1234567890"
    endpoint = "https://example.test/v1"
    path = r"C:\secret\path"

    def fail(*_a: Any, **_k: Any) -> Any:
        raise urllib.error.HTTPError(
            endpoint, 400, "Bad Request", {},
            io.BytesIO(f"{secret} {endpoint} {path}".encode()),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(llm_client.LlmUnavailable) as caught:
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    message = str(caught.value)
    assert secret not in message
    assert endpoint not in message
    assert path in message, "路径是用户自己的文件，报错里留着才可操作"
    assert "[REDACTED]" in message
    assert "[ENDPOINT]" in message


def test_sse_error_frame_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-abcdef1234567890"
    endpoint = "https://example.test/v1"
    path = r"C:\secret\path"

    class _SseErrorReply:
        def __enter__(self) -> _SseErrorReply:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def __iter__(self) -> Any:
            payload = {"error": {"message": f"{secret} {endpoint} {path}"}}
            return iter([f"data: {json.dumps(payload)}\n".encode()])

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: _SseErrorReply())
    with pytest.raises(llm_client.LlmUnavailable) as caught:
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    message = str(caught.value)
    assert secret not in message
    assert endpoint not in message
    assert path in message, "路径是用户自己的文件，报错里留着才可操作"
    assert "[REDACTED]" in message
    assert "[ENDPOINT]" in message


def test_network_error_is_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-abcdef1234567890"
    endpoint = "https://example.test/v1"
    path = r"C:\secret\path"

    def fail(*_a: Any, **_k: Any) -> Any:
        raise urllib.error.URLError(f"Connection refused {secret} {endpoint} {path}")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(llm_client.LlmUnavailable) as caught:
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    message = str(caught.value)
    assert secret not in message
    assert endpoint not in message
    assert path in message, "路径是用户自己的文件，报错里留着才可操作"
    assert "[REDACTED]" in message
    assert "[ENDPOINT]" in message


class _EmptyReply:
    """网关不支持 SSE：一行 data: 都没有，客户端回退非流式路径。"""

    def __enter__(self) -> _EmptyReply:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def __iter__(self) -> Any:
        return iter([b'{"choices": []}\n'])


def test_no_retry_also_covers_the_non_stream_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def empty_then_refused(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            return _EmptyReply()
        raise urllib.error.URLError("Connection refused")

    sleeps = _patch_transport(monkeypatch, empty_then_refused)
    with pytest.raises(llm_client.LlmUnavailable, match="Connection refused"):
        llm_client.client_for(_CONFIGURED, retry=False).ping()
    assert len(calls) == 2
    assert sleeps == []


def test_stream_records_finish_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """流式也要收 finish_reason：没有它，截断与模型胡写在后端看来一模一样。"""
    client = llm_client.client_for(_CONFIGURED)
    frames = [
        "data: "
        + json.dumps(
            {"choices": [{"delta": {"content": '{"a":'}, "finish_reason": None}]}
        ),
        "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length"}]}),
        "data: [DONE]",
    ]
    resp = io.BytesIO(("\n".join(frames) + "\n").encode("utf-8"))
    out = client._read_sse(resp)  # noqa: SLF001 - 包内测试边界
    assert out == '{"a":'
    assert client._last_finish_reason == "length"  # noqa: SLF001


def test_failed_json_still_records_usage_and_keeps_raw_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """解析失败已经花了 token：账要记，原始响应头要留，截断原因要说清。"""
    client = llm_client.client_for(_CONFIGURED)
    seen: dict[str, Any] = {}
    captured: list[dict[str, Any]] = []

    def fake_post(self: Any, payload: dict[str, Any]) -> str:
        seen["payload"] = payload
        self._last_usage = {
            "prompt_tokens": 11,
            "completion_tokens": 22,
            "total_tokens": 33,
        }
        self._last_finish_reason = "length"
        return '{"angles":[{"name":"截断'

    monkeypatch.setattr(llm_client.LlmClient, "_post", fake_post)
    monkeypatch.setattr(
        llm_client.llm_trace, "record_usage", lambda usage: captured.append(usage)
    )
    with pytest.raises(llm_client.LlmLengthExceeded) as caught:
        client.chat_json("s", "u", max_tokens=4096)
    assert seen["payload"]["max_tokens"] == 4096
    assert captured and captured[0]["completion_tokens"] == 22
    assert captured[0]["estimated"] is False
    assert caught.value.finish_reason == "length"
    assert "angles" in caught.value.raw_head


# ── 思考/非思考兼容：网关拒绝可选参数时按名剥离重试 ──────────────────────


def _reject_once_then_ok(
    monkeypatch: pytest.MonkeyPatch, message: str, status: int = 400
) -> tuple[Any, list[dict[str, Any]], dict[str, int]]:
    """第一次 _post 抛带状态码的 LlmUnavailable，第二次返回合法 JSON；记录每次 payload。"""
    client = llm_client.client_for(_CONFIGURED)
    seen: list[dict[str, Any]] = []
    calls = {"n": 0}

    def fake_post(payload: dict[str, Any]) -> str:
        calls["n"] += 1
        seen.append(dict(payload))
        if calls["n"] == 1:
            err = llm_client.LlmUnavailable(f"LLM 请求失败: {status} {message}")
            err.status_code = status  # type: ignore[attr-defined]
            raise err
        return '{"ok": true}'

    monkeypatch.setattr(client, "_post", fake_post)
    monkeypatch.setattr(llm_client.llm_trace, "record_usage", lambda usage: None)
    return client, seen, calls


def test_chat_json_drops_unsupported_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非思考/严格网关不认识 reasoning_effort：剥掉后重试成功，核心字段不动。"""
    client, seen, calls = _reject_once_then_ok(
        monkeypatch, "400 Bad Request: unknown parameter 'reasoning_effort'"
    )
    result = client.chat_json("s", "u")
    assert result == {"ok": True}
    assert calls["n"] == 2
    assert "reasoning_effort" in seen[0]
    assert "reasoning_effort" not in seen[1]
    assert seen[1]["model"] == "m"
    assert seen[1]["messages"]


def test_thinking_disabled_param_is_dropped_when_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式关思考发的 thinking 字段被拒时同样剥离，而不是整条文案失败。"""
    client, seen, _calls = _reject_once_then_ok(
        monkeypatch, "unsupported parameter: thinking"
    )
    client.chat_json("s", "u", thinking_disabled=True)
    assert "thinking" in seen[0]
    assert "thinking" not in seen[1]


def test_unsupported_temperature_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    """固定温度的推理模型拒绝 temperature：该采样字段剥离后用网关默认重试。"""
    client, seen, _calls = _reject_once_then_ok(
        monkeypatch, "temperature is not supported by this model"
    )
    client.chat_json("s", "u")
    assert "temperature" in seen[0]
    assert "temperature" not in seen[1]


def test_unrelated_400_is_not_retried_by_param_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """模型名/请求体其它错误不含可删字段：不重试，原样抛出。"""
    client, _seen, calls = _reject_once_then_ok(monkeypatch, "model not found")
    with pytest.raises(llm_client.LlmUnavailable, match="model not found"):
        client.chat_json("s", "u")
    assert calls["n"] == 1


def test_401_is_not_param_fallback_even_if_it_names_a_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """参数自愈只对 400/422 开放；401 走鉴权/governor 自己的路径，不剥参数掩盖问题。"""
    client, _seen, calls = _reject_once_then_ok(
        monkeypatch, "unrecognized arguments: reasoning_effort", status=401
    )
    with pytest.raises(llm_client.LlmUnavailable):
        client.chat_json("s", "u")
    assert calls["n"] == 1


def test_context_overflow_is_not_swallowed_by_param_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """上下文超限是 LlmContextOverflow 子类：必须原样上抛给压缩重试，不能当参数问题。"""
    client = llm_client.client_for(_CONFIGURED)

    def fake_post(_payload: dict[str, Any]) -> str:
        err = llm_client.LlmContextOverflow("LLM 上下文超限")
        err.status_code = 400  # type: ignore[attr-defined]
        raise err

    monkeypatch.setattr(client, "_post", fake_post)
    with pytest.raises(llm_client.LlmContextOverflow):
        client.chat_json("s", "u")


def test_parse_prose_raises_format_error_but_still_unavailable() -> None:
    """模型直接回解说散文：抛格式子类（可精确纠错），同时仍是 LlmUnavailable
    以兼容所有既有兜底 except。"""
    with pytest.raises(llm_client.LlmResponseFormatError) as caught:
        llm_client.parse_json_blob("这不是 JSON，只是一段解说正文。")
    assert isinstance(caught.value, llm_client.LlmUnavailable)
    assert caught.value.raw_head  # 诊断面仍保留输出开头


def test_parse_truncated_still_raises_length_not_format() -> None:
    """finish_reason=length 优先归类为截断：不能被格式错误分支吞掉。"""
    with pytest.raises(llm_client.LlmLengthExceeded):
        llm_client.parse_json_blob('{"segments": [', finish_reason="length")


def test_thinking_param_family_is_dropped_together() -> None:
    """错误点名任一思考方言时，请求里同组的思考字段一次剥净，减少往返。"""
    payload = {
        "model": "m",
        "reasoning_effort": "low",
        "thinking": {"type": "disabled"},
    }
    dropped = llm_client._rejected_optional_params(
        "unknown parameter: enable_thinking", payload
    )
    assert "reasoning_effort" in dropped
    assert "thinking" in dropped


def test_value_error_without_unsupported_wording_is_not_dropped() -> None:
    """温度值超范围这类错误没有「不支持该字段」措辞：不剥离，避免掩盖配置问题。"""
    assert (
        llm_client._rejected_optional_params(
            "temperature must be between 0 and 2", {"temperature": 9}
        )
        == []
    )


def test_non_stream_null_content_becomes_empty_not_literal_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """思考型网关非流式返回 content=null 时给空串，不能把字符串 'None' 当正文解析。"""
    client = llm_client.client_for(_CONFIGURED)

    def _unavailable(_headers: dict[str, str], _payload: dict[str, Any]) -> str:
        raise llm_client._StreamUnavailable()

    monkeypatch.setattr(client, "_stream_chat", _unavailable)
    monkeypatch.setattr(
        client,
        "_urlopen_with_429_backoff",
        lambda _headers, _body: {
            "choices": [{"message": {"content": None}, "finish_reason": "stop"}]
        },
    )
    assert client._post({}) == ""  # noqa: SLF001 - 同包测试边界
