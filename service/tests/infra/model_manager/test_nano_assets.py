"""Fun-ASR-Nano 运行时的资产登记用例（下载全 mock，不联网）。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import nano_assets


def _zip_bytes(names: tuple[str, ...]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in names:
            zf.writestr(f"funasr-llamacpp-windows-x64/{name}", b"bin")
    return buf.getvalue()


def test_runtime_dir_prefers_avx2(tmp_path: Path) -> None:
    root = nano_assets.tool_dir(tmp_path)
    (root / "cpu").mkdir(parents=True)
    (root / "cpu" / nano_assets.CLI_NAME).write_bytes(b"x")
    (root / "avx2").mkdir()
    (root / "avx2" / nano_assets.CLI_NAME).write_bytes(b"x")
    assert nano_assets.runtime_dir(tmp_path) == root / "avx2"


def test_runtime_dir_falls_back_to_cpu(tmp_path: Path) -> None:
    root = nano_assets.tool_dir(tmp_path)
    (root / "cpu").mkdir(parents=True)
    (root / "cpu" / nano_assets.CLI_NAME).write_bytes(b"x")
    assert nano_assets.runtime_dir(tmp_path) == root / "cpu"
    assert nano_assets.installed(tmp_path) is True


def test_missing_runtime_is_not_installed(tmp_path: Path) -> None:
    assert nano_assets.runtime_dir(tmp_path) is None
    assert nano_assets.installed(tmp_path) is False


def test_install_unpacks_both_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        name: _zip_bytes((nano_assets.CLI_NAME, "llama-funasr-embd.exe"))
        for name, _v, _s, _h in nano_assets._ASSETS
    }

    def fake_download(
        url: str, target: Path, size: int, *, expected_sha256: str = "", cancel=None
    ) -> None:
        name = url.rsplit("/", 1)[-1]
        target.write_bytes(payload[name])

    monkeypatch.setattr(nano_assets, "download_file", fake_download)
    import threading

    result = nano_assets.install(tmp_path, cancel=threading.Event())
    assert result["variants"] == ["avx2", "cpu"]
    assert nano_assets.installed(tmp_path) is True
    assert nano_assets.runtime_dir(tmp_path) == nano_assets.tool_dir(tmp_path) / "avx2"
    marker = nano_assets.marker_state(tmp_path)
    assert marker["tag"] == nano_assets.NANO_TAG
    assert nano_assets.CLI_NAME in marker["files"]


def test_install_without_cli_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_download(
        url: str, target: Path, size: int, *, expected_sha256: str = "", cancel=None
    ) -> None:
        target.write_bytes(_zip_bytes(("readme.txt",)))

    monkeypatch.setattr(nano_assets, "download_file", fake_download)
    import threading

    with pytest.raises(RuntimeError, match="归档形状变了"):
        nano_assets.install(tmp_path, cancel=threading.Event())
