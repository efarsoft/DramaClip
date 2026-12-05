"""同目录临时文件 + fsync + os.replace 的原子写，失败时清理半成品。"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

_REPLACE_LOCK = threading.Lock()


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """原子替换文本文件；并发写使用不同临时名，互不覆盖。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            newline="",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # Windows 并发替换同一目标会随机 WinError 5；只串行化提交，临时写仍并行。
        with _REPLACE_LOCK:
            os.replace(tmp, target)
    except BaseException:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
        raise


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    ensure_ascii: bool = False,
    indent: int | None = 2,
) -> None:
    """原子写 JSON；默认格式与现有 trace/meta 产物保持一致。"""
    text = json.dumps(payload, ensure_ascii=ensure_ascii, indent=indent, default=str)
    atomic_write_text(path, text, encoding="utf-8")
