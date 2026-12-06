"""ffmpeg 的输出按 UTF-8 解码，不看系统 locale（契约测试，与跑用例的机器无关）。

背景（2026-11-24 审查复核）：中文 Windows 上 Python 的默认解码是 GBK，而 ffmpeg
写的是 UTF-8——成片路径或元数据里带一个 GBK 解不了的字节序列，读流线程就抛
UnicodeDecodeError、stderr 变 None。静默体检裹着「失败绝不挡导出」的宽捕获，于是
表现成体检悄悄不跑（正是它自己的 docstring 警告过的那种静默）。

两个落点用不同的进程入口，契约按各自入口各钉一处：静默体检走 ``subprocess.run``
（一次抓全量 stderr），BGM 转码走 ``subprocess.Popen``（要能中途取消）。注意方向：
给进程树全局强制 ``PYTHONIOENCODING=utf-8`` **不是**修法——它会让没钉解码的那几处
变成「子进程写 UTF-8、父进程按 GBK 解」，把一致但受限的现状改成会炸。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import bgm, export_audit


def test_silencedetect_run_is_explicit_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def _fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        seen.update(kwargs)
        # stderr 必须有内容：全空会被 _run_silencedetect 判成「ffmpeg 输出为空」，
        # 那一路走不到解码参数上（契约要钉的是解码，不是这里的行为）。
        return SimpleNamespace(
            returncode=0, stdout="", stderr="[silencedetect @ 0x0] silence_start: 1.2\n"
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)

    stderr = export_audit._run_silencedetect("D:/成片/第一集.mp4")
    assert "silence_start" in stderr
    assert seen.get("encoding") == "utf-8", "ffmpeg 的输出必须显式按 UTF-8 解码"
    assert seen.get("errors") == "replace", "解不了的个别字节替换成 �，不许让整段读流炸掉"


class _FakeProc:
    """够 bgm 的取消轮询用的最小 Popen 替身：poll/communicate 各一次即成功退出。"""

    returncode = 0

    def __init__(self, stderr: str = "") -> None:
        self._stderr = stderr

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        return "", self._stderr

    def poll(self) -> int:
        return 0

    def kill(self) -> None:
        pass


def test_bgm_transcode_popen_is_explicit_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def _fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProc:
        seen.update(kwargs)
        return _FakeProc()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)

    assert bgm.subprocess_run_ffmpeg(Path("a.wav"), Path("a.ogg")) == ""
    assert seen.get("encoding") == "utf-8", "ffmpeg 的输出必须显式按 UTF-8 解码"
    assert seen.get("errors") == "replace", "解不了的个别字节替换成 �，不许让整段读流炸掉"
