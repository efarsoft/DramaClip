"""子进程生命周期收口：Job Object 兜底 + 启动清扫孤儿 + 严格收尸。

背景（2026-12-09 现场）：视觉轨 llama-server 三个跨天孤儿子进程占掉 8GB 显卡的
5.85GB 显存，本地克隆 TTS 加载时抢不到显存，worker 崩/挂，三条渲染各烧 16 分钟
全败。收口点不在 TTS，而在子进程的生死归属：

- ``bind_to_parent``：拉起即挂 kill-on-close 的 Job，父进程无论正常退出、崩溃还是
  被任务管理器结束，子进程都不会留下来（三起孤儿都是父进程中途重启留下的）；
- ``reap_orphans``：启动时按可执行文件全路径清扫上次会话的残留，给存量机器兜底；
- ``stop``：terminate → 等它真退 → 不退再 kill，返回时进程已不在。只发信号不等，
  等于把「它到底退没退」留给下一次拉起去猜——2026-12-09 的失败重建就死在这里。

非 Windows 平台：``bind_to_parent`` 返回 False（无对应机制），``reap_orphans`` 返回
0，``stop`` 仍按 terminate → wait → kill 走。调用方不需要分支。
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_IS_WIN = sys.platform == "win32"
_KILL_ON_JOB_CLOSE = 0x00002000
_EXTENDED_LIMIT_CLASS = 9
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED = 0x1000
_SNAPSHOT_PROCESS = 0x00000002
_MAX_PATH = 32768
_ERROR_NO_MORE_FILES = 18
_INVALID_HANDLE = ctypes.c_void_p(-1).value


if _IS_WIN:  # pragma: no cover - 平台分支，Windows 上全量执行
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _k32.QueryFullProcessImageNameW.restype = wintypes.BOOL

# Job 句柄必须是模块级的：句柄一关，kill-on-close 立刻把子进程全带走。
_JOB: Any = None


def _job_handle() -> Any:
    """懒建本进程的 Job：所有被 bind 的子进程挂同一个，父死即全清。"""
    global _JOB
    if _JOB is not None:
        return _JOB
    handle = _k32.CreateJobObjectW(None, None)
    if not handle:
        logger.warning("创建 Job Object 失败（错误码 %s）", ctypes.get_last_error())
        return None
    info = _EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    ok = _k32.SetInformationJobObject(
        handle,
        _EXTENDED_LIMIT_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        logger.warning("设置 Job kill-on-close 失败（错误码 %s）", ctypes.get_last_error())
        _k32.CloseHandle(handle)
        return None
    _JOB = handle
    return _JOB


def bind_to_parent(proc: Any) -> bool:
    """把子进程挂到 kill-on-close 的 Job：父进程怎么死，子进程都跟着走。

    失败（非 Windows / 句柄不可用 / 权限不足）只记 warning 返回 False——收口是加固，
    不该让一条本来能跑的视觉轨因为加固失败而整条不可用。
    """
    if not _IS_WIN or proc is None:
        return False
    raw = getattr(proc, "_handle", None)
    if raw is None:
        return False
    job = _job_handle()
    if job is None:
        return False
    handle = wintypes.HANDLE(int(raw))
    if not _k32.AssignProcessToJobObject(job, handle):
        logger.warning(
            "子进程挂 Job 失败（pid=%s，错误码 %s）",
            getattr(proc, "pid", "?"),
            ctypes.get_last_error(),
        )
        return False
    return True


def _image_path(pid: int) -> str:
    """按 pid 取可执行文件全路径；取不到返回空串（不猜、不退回名字匹配）。"""
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(_MAX_PATH)
        size = wintypes.DWORD(_MAX_PATH)
        if not _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        _k32.CloseHandle(handle)


def _same_file(left: str, right: str) -> bool:
    """Windows 路径大小写不敏感；比较前统一分隔符，避免 \\ vs / 的假不等。"""
    if not left:
        return False

    def norm(path: str) -> str:
        return path.replace("/", "\\").rstrip("\\").lower()

    return norm(left) == norm(right)


def _live_pids(exe: Path) -> list[int]:
    """快照里镜像路径等于 exe 的进程；本进程自己永远不在候选里。"""
    if not _IS_WIN:
        return []
    target = str(exe)
    snapshot = _k32.CreateToolhelp32Snapshot(_SNAPSHOT_PROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        return []
    found: list[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid and pid != _current_pid():
                name = entry.szExeFile.lower()
                if name == exe.name.lower() and _same_file(_image_path(pid), target):
                    found.append(pid)
            ok = _k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snapshot)
    return found


def _current_pid() -> int:
    return os.getpid()


def reap_orphans(exe: Path) -> int:
    """启动时清掉上次会话残留的可执行文件进程，返回清掉的个数。

    只认「镜像全路径等于 exe」的进程：同名但装在别处的 llama-server 属于别人的
    程序，不在本服务的收口范围。读不到镜像路径的进程一律跳过（宁漏不错杀）。
    """
    if not _IS_WIN or not exe:
        return 0
    reaped = 0
    for pid in _live_pids(Path(exe)):
        handle = _k32.OpenProcess(_PROCESS_TERMINATE, False, pid)
        if not handle:
            logger.warning("清扫残留进程 %s 失败：打不开句柄", pid)
            continue
        try:
            if _k32.TerminateProcess(handle, 1):
                reaped += 1
            else:
                logger.warning("清扫残留进程 %s 失败（错误码 %s）", pid, ctypes.get_last_error())
        finally:
            _k32.CloseHandle(handle)
    return reaped


def stop(proc: Any, *, grace_s: float = 10.0) -> None:
    """terminate → 等真退 → 不退再 kill；返回时进程已不在（或已不是本函数能管的）。

    ``grace_s`` 给 CUDA 上下文一个体面退出的窗口；超时后 kill 是 TerminateProcess，
    一定会断，之后仍等一小段确认回收，避免「信号发了、进程还在占显存」。
    """
    if proc is None:
        return
    poll = getattr(proc, "poll", None)
    if callable(poll) and poll() is not None:
        return
    terminate = getattr(proc, "terminate", None)
    if callable(terminate):
        try:
            terminate()
        except OSError as exc:
            logger.warning("terminate 子进程失败: %s", exc)
    if _wait_exit(proc, grace_s):
        return
    kill = getattr(proc, "kill", None)
    if callable(kill):
        try:
            kill()
        except OSError as exc:
            logger.warning("kill 子进程失败: %s", exc)
    if not _wait_exit(proc, 5.0):
        logger.warning("子进程 kill 后仍未退出（pid=%s）", getattr(proc, "pid", "?"))


def _wait_exit(proc: Any, timeout_s: float) -> bool:
    """等进程退出；没有 wait 的替身对象按 poll 轮询兜底。"""
    wait = getattr(proc, "wait", None)
    if callable(wait):
        try:
            wait(timeout=timeout_s)
            return True
        except Exception:  # noqa: BLE001 - 超时/替身对象都归到这里
            return False
    poll = getattr(proc, "poll", None)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not callable(poll) or poll() is not None:
            return True
        time.sleep(0.1)
    return False
