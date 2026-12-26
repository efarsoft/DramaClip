"""LLM 往返留痕（规格 §9.4）：把真正发出去的 prompt 与原始响应落成文件。

只在能拿到往返的地方落盘：没发请求就不写文件，留一个空壳等于伪造证据。

调用方用 `trace_context` 圈出「一次业务动作」（一条方案/一集分析），范围内每次
`dump_trace` 自动带上同一份业务头（job/mode/angle/episode…）与该次调用的用量；
不圈也能留痕，只是没有归属字段。
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from dramaclip.infra.atomic_file import atomic_write_json
from dramaclip.infra.redaction import redact_value

_HEADER: ContextVar[dict[str, Any] | None] = ContextVar("llm_trace_header", default=None)
_USAGE: ContextVar[dict[str, Any] | None] = ContextVar("llm_trace_usage", default=None)
#: 本次业务动作内各 LLM 阶段「最终降级原因」分类（stage -> 稳定错误类）；
#: 与 usage 一样只在 trace_context 内累计，退出即重置。
_FAILURES: ContextVar[dict[str, str] | None] = ContextVar(
    "llm_trace_failures", default=None
)
_PROMPT_KEY: ContextVar[str] = ContextVar("llm_trace_prompt_key", default="")
_PROMPT: ContextVar[dict[str, Any] | None] = ContextVar("llm_trace_prompt", default=None)
_TRACE_LOCK = threading.Lock()
_TRACE_RESERVED: set[Path] = set()
_TRACE_MAX_BYTES = 512 * 1024 * 1024
_LOGGER = logging.getLogger(__name__)


def trace_path(trace_dir: Path | None, name: str) -> Path | None:
    """留痕文件的唯一拼法：未给目录即不留痕。"""
    if trace_dir is None:
        return None
    return Path(trace_dir) / name


@contextmanager
def trace_context(**fields: Any) -> Iterator[None]:
    """圈一次业务动作：范围内所有留痕共享 trace_id 与这些字段。

    可嵌套（一个方案里再分阶段）：内层继承外层字段并覆盖同名键，退出即还原。
    进入时清空上一条动作的用量——用量是「本次调用」的，不是上个任务的残值。
    """
    header = {**(_HEADER.get() or {}), **fields}
    header.setdefault("trace_id", uuid.uuid4().hex[:12])
    header_token = _HEADER.set(header)
    usage_token = _USAGE.set(None)
    failures_token = _FAILURES.set(None)
    prompt_token = _PROMPT.set(None)
    try:
        yield
    finally:
        _PROMPT.reset(prompt_token)
        _FAILURES.reset(failures_token)
        _USAGE.reset(usage_token)
        _HEADER.reset(header_token)


def _filename_part(value: Any, default: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r"[^\w.-]+", "_", text, flags=re.UNICODE).strip("._-")
    return (text or default)[:48]


def trace_filename(prefix: str, *, round_index: int) -> str:
    """按当前业务身份生成 trace 文件名；无 trace_id 时用随机后缀保证唯一。"""
    header = _HEADER.get() or {}
    parts = [
        _filename_part(prefix, "trace"),
        _filename_part(header.get("job_id"), "job"),
        _filename_part(header.get("angle"), "angle"),
        _filename_part(header.get("variant_index"), "0"),
        f"r{int(round_index)}",
        _filename_part(header.get("trace_id"), uuid.uuid4().hex[:12]),
    ]
    return "_".join(parts) + ".json"


def set_prompt_key(key: str) -> None:
    """声明下一次调用属于哪条可编辑提示词（`llm_prompts.SPECS` 键或稳定别名）。

    与 `trace_context` 分开：业务头按「一条方案/一集」圈，提示词身份按「一次
    往返」换——同一条方案里编剧、标题、评分用的是不同提示词。
    """
    _PROMPT_KEY.set(key)


def stamp_prompt(system: str) -> None:
    """把当前提示词键与 system 内容摘要标识写进信封。

    版本取内容 sha256 前 10 位，不维护手工版本号：改了 system，标识自然变，
    trace 永远指得回真正发出去的那段文字。
    """
    key = _PROMPT_KEY.get()
    if not key:
        _PROMPT.set(None)
        return
    _PROMPT.set(
        {
            "prompt_key": key,
            "prompt_version": hashlib.sha256(system.encode("utf-8")).hexdigest()[:10],
        }
    )


def record_usage(usage: dict[str, Any] | None) -> None:
    """累计当前业务动作内的 LLM 用量（一次动作可能有多轮重试/多段调用）。

    信封里的 `usage` 因此是「本动作到目前为止」的累计值，不是最后一次往返；
    同一次动作多次 `dump_trace` 会看到递增的同一个数，`calls` 记调用轮数。
    """
    if not usage:
        return
    previous = _USAGE.get() or {}
    merged = {
        "prompt_tokens": int(previous.get("prompt_tokens") or 0)
        + int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(previous.get("completion_tokens") or 0)
        + int(usage.get("completion_tokens") or 0),
        "total_tokens": int(previous.get("total_tokens") or 0)
        + int(usage.get("total_tokens") or 0),
        "calls": int(previous.get("calls") or 0) + 1,
        "estimated": bool(previous.get("estimated")) or bool(usage.get("estimated")),
    }
    _USAGE.set(merged)


def current_usage() -> dict[str, Any]:
    """当前 `trace_context` 内累计用量的只读快照；未圈上下文或无成功往返时为空。

    供批次指标在退出上下文前回收 calls/token；返回副本，调用方修改不影响累计态。
    """
    return dict(_USAGE.get() or {})


def record_failure(stage: str, kind: str) -> None:
    """记录某 LLM 阶段最终降级/失败的稳定分类（如 rate_limited/LlmQuotaExceeded）。

    一个阶段在一次业务动作内只保留最终原因（客户端内部重试已自行消化）；不记
    异常正文。未圈 trace_context 时绑定到当前上下文，仅不被批次回收，不影响调用。
    """
    if not stage or not kind:
        return
    bucket = dict(_FAILURES.get() or {})
    bucket[str(stage)] = str(kind)
    _FAILURES.set(bucket)


def current_failures() -> dict[str, str]:
    """当前 `trace_context` 内各阶段最终失败分类的副本；无失败时为空 dict。"""
    return dict(_FAILURES.get() or {})


def _reserve_trace_path(path: Path) -> Path:
    """同一进程内预留唯一落点；首次保持调用方名字，碰撞才加随机后缀。"""
    with _TRACE_LOCK:
        candidate = path
        while candidate in _TRACE_RESERVED or candidate.exists():
            candidate = path.with_name(
                f"{path.stem}_{uuid.uuid4().hex[:12]}{path.suffix}"
            )
        _TRACE_RESERVED.add(candidate)
        return candidate


def dump_trace(path: Path | None, payload: dict[str, Any]) -> None:
    """脱敏后原子写 system/user/原始响应；失败可见但不阻断出片。"""
    if path is None:
        return
    target = _reserve_trace_path(path)
    try:
        trace: dict[str, Any] = dict(_HEADER.get() or {})
        prompt = _PROMPT.get()
        if prompt:
            trace.update(prompt)
        usage = _USAGE.get()
        if usage:
            trace["usage"] = usage
        merged = {**payload}
        if trace:
            merged.setdefault("trace", trace)
        atomic_write_json(target, redact_value(merged), ensure_ascii=False, indent=2)
    except OSError:
        _LOGGER.warning("LLM trace 写入失败: %s", target, exc_info=True)
    finally:
        with _TRACE_LOCK:
            _TRACE_RESERVED.discard(target)


def prune_traces(
    trace_dir: Path | None,
    *,
    keep_days: int = 14,
    max_files: int = 5000,
    max_bytes: int | None = _TRACE_MAX_BYTES,
) -> int:
    """trace 目录轮转（P2-4）：mtime 早于 keep_days 的删掉；仍超额按最旧先删到帽内。

    LLM 每次往返落一个 JSON，长跑若干月后是数万个小文件的慢性累积——检索变慢、
    备份变重。删不掉的（占用中）静默留给下轮。返回本次删除数（只算真删掉的）。
    """
    if trace_dir is None:
        return 0
    root = Path(trace_dir)
    if not root.is_dir():
        return 0
    import time

    cutoff = time.time() - keep_days * 86400
    removed = 0
    files: list[tuple[Path, float, int]] = []
    for path in root.rglob("*.json"):
        try:
            stat = path.stat()
            if stat.st_mtime < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
            else:
                files.append((path, stat.st_mtime, stat.st_size))
        except OSError:
            continue  # 单文件失败不挡其余与启动
    files.sort(key=lambda item: item[1])
    if len(files) > max_files:
        for path, _mtime, _size in files[: len(files) - max_files]:
            try:
                path.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
        files = files[len(files) - max_files :]
    if max_bytes is not None:
        total = sum(size for _path, _mtime, size in files)
        for path, _mtime, size in files:
            if total <= max_bytes:
                break
            try:
                path.unlink(missing_ok=True)
                removed += 1
                total -= size
            except OSError:
                continue
    return removed
