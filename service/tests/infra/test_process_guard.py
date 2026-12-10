"""process_guard：真进程收尸 + 孤儿枚举边界（不误杀、不碰自己）。

2026-12-09：三个跨天孤儿 llama-server 占掉 5.85GB 显存，本地克隆 TTS 全败。
本文件守三件事——收尸要等到进程真不在、孤儿清扫只认镜像全路径、自己永不在候选里。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from dramaclip.infra import process_guard

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Job Object 与进程快照是 Windows 语义"
)


def _sleep_proc() -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])


def test_stop_waits_until_process_gone() -> None:
    """收尸返回时进程必须已退出：只发信号不等，下一次拉起就会抢不到显存。"""
    proc = _sleep_proc()
    assert process_guard.stop(proc, grace_s=5.0) is None
    assert proc.poll() is not None


def test_stop_is_noop_for_exited_process() -> None:
    proc = _sleep_proc()
    proc.terminate()
    proc.wait(timeout=5)
    process_guard.stop(proc, grace_s=5.0)


def test_bind_to_parent_attaches_real_child() -> None:
    proc = _sleep_proc()
    try:
        assert process_guard.bind_to_parent(proc) is True
    finally:
        process_guard.stop(proc, grace_s=5.0)


def test_reap_skips_missing_executable(tmp_path: Path) -> None:
    assert process_guard.reap_orphans(tmp_path / "nope.exe") == 0


def test_reap_does_not_count_unopenable_pid(monkeypatch: pytest.MonkeyPatch) -> None:
    """枚举到打不开句柄的 pid（已退出/权限不足）只记 warning，不计入清扫数。"""
    monkeypatch.setattr(process_guard, "_live_pids", lambda _exe: [999_999])
    assert process_guard.reap_orphans(Path("C:/x/llama-server.exe")) == 0


def test_live_pids_never_lists_self() -> None:
    """本进程的镜像就是 python.exe：清扫候选里永远不许出现自己。"""
    pids = process_guard._live_pids(Path(sys.executable))
    assert os.getpid() not in pids


def test_same_file_normalizes_separators_and_case() -> None:
    assert process_guard._same_file(
        "C:/Tools/llama-server.exe", "c:\\tools\\LLAMA-SERVER.EXE"
    )
    assert not process_guard._same_file("", "c:\\tools\\llama-server.exe")
    assert not process_guard._same_file(
        "D:\\other\\llama-server.exe", "c:\\tools\\llama-server.exe"
    )
