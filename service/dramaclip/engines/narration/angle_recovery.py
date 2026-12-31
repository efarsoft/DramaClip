"""选题链失败分类与下一次尝试的纠错反馈。

选题每轮最多调用两次模型：返回无法解析的 JSON、服务不可达、或输出通过不了
业务校验，三者要区别对待。格式问题不能把模型自己输出的大段散文原样回喂给
下一轮；服务问题根本没拿到模型输出，不该提示「输出没通过校验」；业务校验
原因（缺字段、接地失败等）则需要逐字保留给模型改。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from dramaclip.engines.semantic.llm_client import (
    LlmContextOverflow,
    LlmResponseFormatError,
    LlmUnavailable,
)

_FORMAT_FEEDBACK = (
    "没有返回可解析的 JSON（可能直接输出了散文或解说正文）。"
    "本轮只输出系统约定的单个 JSON 对象（顶层 {\"angles\": [...]}），"
    "不要解说正文、Markdown 代码围栏或任何解释文字；字段名与类型严格按系统约定。"
)
_FORMAT_TERMINAL = (
    "模型连续未按约定的 JSON 结构返回。这通常是当前文案模型的结构化输出能力不足，"
    "建议在引擎中心切换更强的文案模型后重试，或减少单批选题的集数后重试；"
    "原始返回已记入诊断日志。"
)
_MAX_DETAIL_CHARS = 300


def error_kind(exc: BaseException) -> str:
    """把异常归为 format（模型没给可解析 JSON）/ service（服务类） / quality（业务校验）。"""
    if isinstance(exc, LlmResponseFormatError):
        return "format"
    if isinstance(exc, LlmUnavailable):
        return "service"
    return "quality"


def _field_feedback(exc: ValidationError) -> str:
    details: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(part) for part in err.get("loc", ())) or "根对象"
        details.append(f"{loc} {err.get('msg', '')}".strip())
    return "JSON 字段不符合约定：" + "；".join(details)


def feedback_text(exc: BaseException) -> str:
    """下一轮提示词要带上的失败说明；服务类返回空串（模型没响应对应，重问原题）。"""
    kind = error_kind(exc)
    if kind == "format":
        return _FORMAT_FEEDBACK
    if kind == "service":
        return ""
    if isinstance(exc, ValidationError):
        return _field_feedback(exc)
    return f"{type(exc).__name__}: {exc}"


def record_failure(exc: BaseException) -> tuple[str, dict[str, Any]]:
    """返回 (写入下一轮提示词的失败说明, 写入追踪记录的尝试条目)。"""
    kind = error_kind(exc)
    feedback = feedback_text(exc)
    message = (
        feedback if isinstance(exc, ValidationError) else f"{type(exc).__name__}: {exc}"
    )
    entry: dict[str, Any] = {"error": message, "error_kind": kind}
    if isinstance(exc, LlmUnavailable):
        if exc.raw_head:
            entry["raw_head"] = exc.raw_head
        if exc.finish_reason:
            entry["finish_reason"] = exc.finish_reason
        if exc.status_code is not None:
            entry["status_code"] = exc.status_code
    if feedback:
        entry["feedback"] = feedback
    return feedback, entry


def _attempt_detail(item: dict[str, Any]) -> str:
    if item.get("error_kind") == "format":
        return "模型没有返回可解析的 JSON"
    text = " ".join(str(item.get("error") or "未知原因").split())
    if len(text) > _MAX_DETAIL_CHARS:
        text = text[:_MAX_DETAIL_CHARS] + "…"
    return text


def terminal_error(
    k: int, attempts: list[dict[str, Any]], last_exc: Exception | None
) -> str:
    """两次都失败后的用户可见错误：短、可行动，不把模型散文整段拼进异常。"""
    prefix = f"选题未产出 {k} 条合格角度"
    if isinstance(last_exc, LlmContextOverflow):
        return (
            prefix
            + "：LLM 上下文超限，已压缩转写仍超出模型上限；"
            "请换用更长上下文的模型，或减少单批选题的集数"
        )
    if last_exc is not None and error_kind(last_exc) == "format":
        return f"{prefix}：{_FORMAT_TERMINAL}"
    detail = "；".join(
        _attempt_detail(item) for item in attempts if item.get("error") or item.get("error_kind")
    )
    return f"{prefix}：{detail or '未知原因'}"
