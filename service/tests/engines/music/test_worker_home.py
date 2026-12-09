"""配乐 worker 的归属运行时：必须由 music-venv 拉起，不能落到共用的 tts-venv。

ACE-Step 只装在 music-venv（torch 2.7.1 钉版隔离）。此前引擎走 worker 桥的缺省取法，
配乐 worker 被 tts-venv 的解释器拉起（2026-12-08 打桩截启动参数实锤）：没装配音
运行环境时报「本地配音…去配音页修」，装了则因那里没有 acestep 而启动失败——装完
配乐运行环境、下完模型点生成照样出不了曲。这里钉住解释器的归属与缺环境时的指路。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from dramaclip.engines.music import engine as music_engine
from dramaclip.engines.music.workers import acestep_worker
from dramaclip.infra import runtime_copy
from dramaclip.infra.model_manager import music_runtime, worker_bridge


class _FakeProc:
    """假 worker 进程：吐一行就绪回执（本文件只验启动参数，不发请求）。"""

    def __init__(self, ready: dict[str, object]) -> None:
        line = (json.dumps(ready) + "\n").encode("utf-8")
        self.stdout = io.TextIOWrapper(io.BytesIO(line), encoding="utf-8")
        self.stdin = io.StringIO()
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        self.returncode = 1


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """截下 worker 桥实际执行的命令行；真进程不启动。"""
    calls: list[list[str]] = []
    monkeypatch.setattr(worker_bridge, "_ACTIVE_WORKERS", [])
    monkeypatch.setattr(
        worker_bridge.subprocess,
        "Popen",
        lambda cmd, **_kw: calls.append([str(part) for part in cmd]) or _FakeProc({"ready": True}),
    )
    yield calls
    worker_bridge.shutdown_venv_workers()


def _venv(data_dir: Path, name: str) -> Path:
    py = data_dir / "runtimes" / name / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    return py


def test_worker_is_launched_by_the_music_runtime_not_the_speech_one(
    tmp_path: Path, launched: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """两份运行时都在场：配乐 worker 必须由 music-venv 的解释器执行。"""
    monkeypatch.setattr(music_engine, "_acestep_importable", lambda: False)
    data = tmp_path / "data"
    _venv(data, "tts-venv")
    music = _venv(data, "music-venv")
    acestep = music_runtime.venv_dir(data) / "Lib" / "site-packages" / "acestep"
    acestep.mkdir(parents=True)
    (acestep / "__init__.py").write_text("", encoding="utf-8")
    assert music_runtime.installed(data) is True
    engine = music_engine.AceStepEngine(data / "models", data_dir=data)

    worker = engine._ensure_worker()

    assert len(launched) == 1, "只启动一个 worker 进程"
    assert launched[0][:2] == [str(music), str(Path(acestep_worker.__file__))]
    assert worker.ready == {"ready": True}


def test_missing_music_runtime_points_at_the_music_tab(
    tmp_path: Path, launched: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """只装了配音运行环境：不许拿它顶上，也不许把人送去配音页。"""
    monkeypatch.setattr(music_engine, "_acestep_importable", lambda: False)
    data = tmp_path / "data"
    _venv(data, "tts-venv")
    engine = music_engine.AceStepEngine(data / "models", data_dir=data)

    with pytest.raises(RuntimeError) as caught:
        engine._ensure_worker()

    text = str(caught.value)
    assert "引擎中心 · 配乐 BGM" in text
    assert "安装运行环境" in text
    # 「配音/语音识别」会把人送错页；统一标记会让桌面端任务页挂「去配音页修复」
    for wrong in ("配音", "语音识别", runtime_copy.MISSING_RUNTIME_MARK):
        assert wrong not in text, wrong
    assert launched == [], "解释器不在就不该启动任何进程"
