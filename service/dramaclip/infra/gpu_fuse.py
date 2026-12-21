"""GPU 后端熔断的持久账：服务重启后不再重撞已证不可用的后端。

进程内熔断在重启时会清空，于是「驱动/变体不匹配」的机器每次启动都先起 CUDA、
崩溃、再回落 CPU。落盘到 ``<data_dir>/runtime/gpu_fuse.json``（按后端记原因与
触发时的已装变体）：重启后直接走 CPU；重装/升级到别的变体会因变体对不上而自动
失效（同变体重装时由安装完成路径显式清账）。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from dramaclip.infra.atomic_file import atomic_write_json

_REL = Path("runtime") / "gpu_fuse.json"
_LOCK = threading.Lock()
#: 本进程记录过熔断的 data_dir，供无参 clear() 逐个清账。
_DIRS: set[str] = set()


def fuse_path(data_dir: Path) -> Path:
    return Path(data_dir) / _REL


def _root_str(data_dir: Path) -> str:
    try:
        return str(Path(data_dir).resolve())
    except OSError:
        return str(data_dir)


def _read(data_dir: Path) -> dict[str, dict[str, str]]:
    try:
        raw = json.loads(fuse_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for backend, item in raw.items():
        if not isinstance(item, dict) or not isinstance(item.get("reason"), str):
            continue
        out[str(backend)] = {
            "reason": item["reason"],
            "variant": str(item.get("variant") or ""),
        }
    return out


def reason(data_dir: Path, backend: str, *, variant: str = "") -> str:
    """该后端当前是否熔断；记录时的变体与当前已装变体不同视为已失效。"""
    if not backend or backend == "cpu":
        return ""
    with _LOCK:
        item = _read(data_dir).get(backend)
    if item is None:
        return ""
    stored = item.get("variant", "")
    if stored and variant and stored != variant:
        return ""
    return item["reason"]


def record(data_dir: Path, backend: str, text: str, *, variant: str = "") -> None:
    if not backend or backend == "cpu":
        return
    with _LOCK:
        _DIRS.add(_root_str(data_dir))
        table = _read(data_dir)
        table[backend] = {"reason": (text or "").strip()[:500], "variant": variant}
        try:
            atomic_write_json(fuse_path(data_dir), table)
        except OSError:
            return  # 账本写不进去不挡主流程，下一轮还会再记


def clear(data_dir: Path | None = None, backend: str | None = None) -> None:
    """清熔断账：给 data_dir 清该目录（可按后端），不给则清本进程记录过的全部目录。"""
    with _LOCK:
        if data_dir is None:
            targets = [Path(raw) for raw in _DIRS]
            _DIRS.clear()
        else:
            targets = [Path(data_dir)]
        for target in targets:
            if backend is None:
                try:
                    fuse_path(target).unlink(missing_ok=True)
                except OSError:
                    continue
                continue
            table = _read(target)
            if table.pop(backend, None) is None:
                continue
            try:
                if table:
                    atomic_write_json(fuse_path(target), table)
                else:
                    fuse_path(target).unlink(missing_ok=True)
            except OSError:
                continue
