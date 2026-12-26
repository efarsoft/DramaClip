"""画面理解单集批次指标的 ContextVar 桶（性能埋点，只读旁路）。

画面理解会话（本地 llama-server / 云端 VL）是跨集复用对象，不能把“本集几组、
每组多久”挂在会话实例上。分析流程在调用外层开一个批次作用域，公共分组流程
``vision.runtime._describe_with`` 在成功完成后把聚合标量 publish 进当前桶，
流程退出作用域时取回落 ``vision_batch`` 指标。

与云端 ASR 不同，组耗时由请求函数计时后随结果返回、在调用线程归并，因此不涉及
线程池内回写 ContextVar。作用域外的 publish 为空操作，不影响任何直接调用方。
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_CURRENT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "dramaclip_vision_batch", default=None
)


@contextmanager
def vision_batch() -> Iterator[dict[str, Any]]:
    """圈定一次画面理解批次；桶即聚合结果，退出后还原外层作用域。"""
    bucket: dict[str, Any] = {}
    token = _CURRENT.set(bucket)
    try:
        yield bucket
    finally:
        _CURRENT.reset(token)


def publish(stats: dict[str, Any]) -> None:
    """把一组聚合标量并入当前批次；无作用域时为空操作。"""
    bucket = _CURRENT.get()
    if bucket is not None:
        bucket.update(stats)


def current() -> dict[str, Any]:
    """当前批次桶的防御性副本；未开作用域时为空。"""
    return dict(_CURRENT.get() or {})
