"""music 运行时的两处归档下载必须带 SHA256；缺校验由 _fetch_first 统一拒绝。"""

from __future__ import annotations

import threading
import zipfile
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import music_runtime, runtime_assets, tts_runtime


def test_install_passes_sha_for_uv_and_acestep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, str]] = []

    def fake_create_venv(_uv: Path, venv: Path, python_exe: Path | None = None) -> None:
        (venv / "Scripts").mkdir(parents=True)
        (venv / "Scripts" / "python.exe").write_bytes(b"py")

    def fake_download(
        _url: str,
        target: Path,
        _size: int,
        *,
        expected_sha256: str,
        cancel: threading.Event,
    ) -> None:
        seen.append((target.name, expected_sha256))
        target.parent.mkdir(parents=True, exist_ok=True)
        member = "uv/uv.exe" if target.name == "uv.zip" else "ace-step/pyproject.toml"
        with zipfile.ZipFile(target, "w") as zf:
            zf.writestr(member, b"x")

    monkeypatch.setattr(runtime_assets, "base_dir", lambda: tmp_path / "resources")
    monkeypatch.setattr(runtime_assets, "download_file", fake_download)
    monkeypatch.setattr(music_runtime, "_uv_create_venv", fake_create_venv)
    monkeypatch.setattr(music_runtime, "_install_torch", lambda *_args: None)
    monkeypatch.setattr(music_runtime, "_uv_run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tts_runtime, "_gpu_variant", lambda: "cpu")
    monkeypatch.setattr(tts_runtime, "_venv_imports_ok", lambda *_args: True)

    music_runtime.install(tmp_path, cancel=threading.Event())

    assert seen == [
        ("uv.zip", music_runtime._UV_ZIP_SHA256),
        ("acestep-src.zip", music_runtime._ACESTEP_ZIP_SHA256),
    ]
    assert music_runtime._UV_ZIP_SHA256 == tts_runtime._UV_ZIP_SHA256
    assert len(music_runtime._ACESTEP_ZIP_SHA256) == 64
