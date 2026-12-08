"""本机内存/磁盘探测（零依赖，std only）——GPU 探测在 gpu.py。

磁盘取数据目录所在盘的可用空间：模型与产物都落数据目录，数据盘满才是真实
约束，系统盘满不影响。数据目录位置以注入的为准（paths.data_root）。
"""

from __future__ import annotations

import ctypes
import shutil
import sys
import threading
from pathlib import Path

from dramaclip.infra import paths

_LOCK = threading.Lock()
_CACHE: dict[str, float] | None = None


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _disk_free() -> int:
    """数据目录所在盘的可用字节。

    量盘根而不是目录本身：目录还没建出来（全新安装的第一次自检）时
    ``disk_usage(目录)`` 会直接抛错——一退回用户主目录，量的就成了系统盘。
    盘本身取不到（移动硬盘拔了）才退回用户主目录所在盘。
    """
    try:
        return shutil.disk_usage(paths.data_root().anchor).free
    except OSError:
        return shutil.disk_usage(Path.home()).free


def _query_once() -> dict[str, float]:
    # GlobalMemoryStatusEx 是 Windows API，本探测只在该平台有实现；早退护栏同时是
    # 给 mypy 的平台契约（linux 口径下后续分支不可达，windll 不再报 attr-defined，
    # 也免掉平台相关的 ignore 在另一口径下变 unused-ignore）。
    if sys.platform != "win32":
        return {}
    stat = _MemoryStatusEx()
    stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
    ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    if not ok:
        return {}
    return {
        "ram_total_gb": round(stat.ullTotalPhys / 1024**3, 1),
        "ram_free_gb": round(stat.ullAvailPhys / 1024**3, 1),
        "disk_free_gb": round(_disk_free() / 1024**3, 1),
    }


def specs(force: bool = False) -> dict[str, float]:
    """内存总量/可用 + 数据盘可用（GB，一位小数）。进程内缓存，force 重测。

    探测在锁外执行（2026-12-05 A0-3 拆锁）：``_query_once`` 走 Windows API +
    磁盘用量，慢盘上可数百毫秒；锁内跑会让所有并发 ``specs`` 调用一起等这把
    全局锁。并发 force 各探测一次（幂等，只多花一次重复劳动，不再串行）。
    探测失败时保留旧缓存——不把已知事实砸成未知。
    """
    global _CACHE
    with _LOCK:
        cached = _CACHE
    if cached is not None and not force:
        return dict(cached)
    try:
        fresh = _query_once()
    except Exception:  # noqa: BLE001 - 探测失败不阻塞 health，返回空由前端显示未知
        fresh = dict(cached) if cached is not None else {}
    with _LOCK:
        _CACHE = fresh
    return dict(fresh)
