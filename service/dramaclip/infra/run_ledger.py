"""引擎「最近一次真实运行」的账本：给「就绪」找一个跑过的凭据。

为什么需要它：`ready` 目前由「文件校验过 + 自检加载过」折算，两条都是**加载期**证据。
真机 2026-12-08 六条出片全红时，配音页仍标着「就绪 10.22GB」——文件在、自检也过过，
但运行环境已经坏了。加载得过不等于推得出，所以「就绪」这句话必须由一次**真的合成成功**
背书，或者老实说「还没真跑过」。

账本落在 `data/runtime/last_runs.json`：一行一个引擎（键 = create_tts 的引擎名，
如 indextts2 / kokoro / cosyvoice），记最近一次的毫秒时间、成败与一句原因。
写盘走临时文件 + `os.replace`，读的一方永远看不到半截文件；同一引擎 30 秒内重复成功
只写一次（一段一段的合成会把这里写成热路径，账本只需要「最近」）。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

LEDGER_REL = Path("runtime") / "last_runs.json"
THROTTLE_MS = 30_000
_NOTE_LIMIT = 200
_LOCK = threading.Lock()
_last_write_ms: dict[str, int] = {}


def ledger_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / LEDGER_REL


def _read(path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): value for key, value in raw.items() if isinstance(value, dict)}


def record(
    data_dir: Path | str | None,
    engine: str,
    *,
    ok: bool,
    note: str = "",
    now_ms: int | None = None,
) -> None:
    """记一次真实运行。写盘失败只吞掉——账本是证据层，不该让一次成功反咬成失败。"""
    name = str(engine or "").strip()
    if not name or data_dir is None:
        return
    stamp = int(now_ms if now_ms is not None else time.time() * 1000)
    with _LOCK:
        previous = _last_write_ms.get(name)
        if ok and previous is not None and stamp - previous < THROTTLE_MS:
            return
        _last_write_ms[name] = stamp
        path = ledger_path(data_dir)
        rows = _read(path)
        rows[name] = {"ts": stamp, "ok": bool(ok), "note": str(note)[:_NOTE_LIMIT]}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            # 写不进去就把节流记忆退回去，下一次成功还能重试，不会一整天不记账
            _last_write_ms.pop(name, None)
            return


def load(data_dir: Path | str | None) -> dict[str, dict[str, Any]]:
    """读账本；没有账本 = 一件都还没真跑过（空 dict，不是异常）。"""
    if data_dir is None:
        return {}
    return _read(ledger_path(data_dir))


def reset_cache() -> None:
    """测试用：清掉进程内的节流记忆，让同一秒内的两次记录都能落盘。"""
    with _LOCK:
        _last_write_ms.clear()
