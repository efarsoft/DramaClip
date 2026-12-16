"""智能运行环境安装优先使用安装包内置基础资源，不访问 GitHub。"""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.infra.model_manager import runtime_assets, tts_runtime


def test_install_uses_bundled_uv_python_and_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundled_python = tmp_path / "bundled-python.exe"
    bundled_python.write_bytes(b"py")
    archives: list[str] = []
    venv_python: list[Path | None] = []

    def fake_uv(target: Path) -> bool:
        target.write_bytes(b"uv")
        return True

    def fake_venv(_uv: Path, venv: Path, python_exe: Path | None = None) -> None:
        venv_python.append(python_exe)
        (venv / "Scripts").mkdir(parents=True)
        (venv / "Scripts" / "python.exe").write_bytes(b"py")

    def fake_archive(
        name: str,
        target: Path,
        _size: int,
        _sha: str,
        _sources: list[str],
        _cancel: threading.Event,
    ) -> Path:
        archives.append(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"archive")
        return target

    def fake_zip(_archive: Path, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        if dest.name == "indextts-src":
            (dest / "pyproject.toml").write_text("", encoding="utf-8")
        else:
            (dest / "cosyvoice" / "cli").mkdir(parents=True)
            (dest / "cosyvoice" / "cli" / "cosyvoice.py").write_text("", encoding="utf-8")

    def fake_tar(_archive: Path, dest: Path) -> None:
        (dest / "matcha").mkdir(parents=True)
        (dest / "matcha" / "__init__.py").write_text("", encoding="utf-8")

    def no_fetch(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("内置基础资源齐全时不应访问 GitHub")

    monkeypatch.setattr(runtime_assets, "copy_bundled_uv", fake_uv)
    monkeypatch.setattr(runtime_assets, "ensure_python", lambda _root: bundled_python)
    monkeypatch.setattr(runtime_assets, "materialize_archive", fake_archive)
    monkeypatch.setattr(tts_runtime, "_fetch_first", no_fetch)
    monkeypatch.setattr(tts_runtime, "_create_venv", fake_venv)
    monkeypatch.setattr(tts_runtime, "_gpu_variant", lambda: "cpu")
    monkeypatch.setattr(tts_runtime, "_install_torch", lambda *_a: None)
    monkeypatch.setattr(tts_runtime, "_run_uv", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_runtime.runtime_groups, "install_groups", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_runtime.runtime_groups, "assert_groups_importable", lambda *_a: None)
    monkeypatch.setattr(tts_runtime, "_install_ort", lambda *_a, **_k: None)
    monkeypatch.setattr(tts_runtime, "_extract_zip_stripped", fake_zip)
    monkeypatch.setattr(tts_runtime, "_extract_tar_stripped", fake_tar)
    monkeypatch.setattr(
        tts_runtime.cosyvoice_patch, "patch_cosyvoice_training_imports", lambda *_a: None
    )
    monkeypatch.setattr(tts_runtime, "status", lambda *_a: {"installed": True})
    monkeypatch.setattr(tts_runtime, "invalidate_status", lambda *_a: None)
    monkeypatch.setattr(tts_runtime, "_worker_script", lambda *_a: Path("worker.py"))
    monkeypatch.setattr(
        tts_runtime.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0)
    )

    tts_runtime.install(tmp_path, cancel=threading.Event())

    assert venv_python == [bundled_python]
    assert archives == ["indextts-src.zip", "cosyvoice-src.zip", "matcha.tar.gz"]
