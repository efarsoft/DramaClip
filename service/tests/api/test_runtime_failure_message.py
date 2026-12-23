"""运行时安装作业失败文案：根因类型、可执行建议与异常文本去重。

背景：旧配音环境安装连续失败时，作业里只有一句安装器文案（「venv 已建但
indextts 导入异常」），真实异常类型/堆栈被吞。线程堆栈由 job_runner 落日志，
作业 error 这里负责把根因类别和下一步讲清楚。
"""

from __future__ import annotations

import errno
import urllib.error

from dramaclip.api.models_runtime import _failure_with_origin


def _raise_chain() -> None:
    inner = urllib.error.URLError("reset by peer")
    outer = RuntimeError(f"IndexTTS 归档全部源下载失败: {inner}")
    raise outer from inner


def test_download_failure_names_root_type_and_network_hint() -> None:
    try:
        _raise_chain()
    except RuntimeError as exc:
        msg = _failure_with_origin(exc)

    assert "全部源下载失败" in msg
    assert "URLError" in msg, "外层话术压住第三方异常时仍要给出根因类型"
    assert "网络" in msg or "离线安装包" in msg
    assert "出处：" in msg
    # 根因文本已被 f-string 拼进主消息：不得再整句重复一遍。
    assert msg.count("reset by peer") == 1


def test_disk_full_gets_space_hint() -> None:
    exc = OSError(errno.ENOSPC, "No space left on device")
    msg = _failure_with_origin(exc)

    assert "磁盘空间" in msg


def test_checksum_failure_gets_redownload_hint() -> None:
    exc = OSError("SHA256 校验失败：期望 aaa，实际 bbb")
    msg = _failure_with_origin(exc)

    assert "重新下载" in msg or "离线安装包" in msg
    assert "SHA256" in msg


def test_cancelled_job_gets_no_repair_advice() -> None:
    msg = _failure_with_origin(RuntimeError("已取消"))

    assert "已取消" in msg
    assert "重试" not in msg
    assert "离线安装包" not in msg
