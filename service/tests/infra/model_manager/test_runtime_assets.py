"""安装包内置基础运行资源：优先复用、校验失败回退、绝不拉 GPU 变体。"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from dramaclip.infra.model_manager import runtime_assets


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_base_dir_uses_resources_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DRAMACLIP_RESOURCES_DIR", str(tmp_path))
    assert runtime_assets.base_dir() == tmp_path / "runtime-base"


def test_bundled_uv_python_and_archive_are_discovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runtime-base"
    monkeypatch.setattr(runtime_assets, "base_dir", lambda: root)
    (root / "python" / "cpython-3.11").mkdir(parents=True)
    (root / "python" / "cpython-3.11" / "python.exe").write_bytes(b"py")
    (root / "uv.exe").write_bytes(b"uv")
    (root / "archives").mkdir()
    payload = b"archive"
    (root / "archives" / "src.zip").write_bytes(payload)

    assert runtime_assets.bundled_uv() == root / "uv.exe"
    assert runtime_assets.bundled_python() == root / "python" / "cpython-3.11" / "python.exe"
    assert runtime_assets.bundled_archive("src.zip", len(payload), _sha(payload)) == (
        root / "archives" / "src.zip"
    )
    assert runtime_assets.bundled_archive("src.zip", len(payload) + 1, _sha(payload)) is None
    assert runtime_assets.bundled_archive("src.zip", len(payload), _sha(b"other")) is None


def test_ensure_python_copies_runtime_out_of_install_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runtime-base"
    monkeypatch.setattr(runtime_assets, "base_dir", lambda: root)
    source = root / "python" / "cpython-3.11"
    source.mkdir(parents=True)
    (source / "python.exe").write_bytes(b"py")
    (source / "python311.dll").write_bytes(b"dll")

    target = tmp_path / "data" / "runtimes" / "python-3.11"
    assert runtime_assets.ensure_python(target) == target / "python.exe"
    assert (target / "python311.dll").is_file()
    assert runtime_assets.ensure_python(target) == target / "python.exe"


def test_materialize_archive_prefers_bundled_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runtime-base"
    monkeypatch.setattr(runtime_assets, "base_dir", lambda: root)
    (root / "archives").mkdir(parents=True)
    payload = b"archive"
    bundled = root / "archives" / "src.zip"
    bundled.write_bytes(payload)

    def no_download(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("内置归档有效时不应访问网络")

    monkeypatch.setattr(runtime_assets, "download_file", no_download)
    result = runtime_assets.materialize_archive(
        "src.zip", tmp_path / "src.zip", len(payload), _sha(payload),
        ["https://example.invalid/src.zip"], threading.Event(),
    )
    assert result == bundled


def test_materialize_archive_downloads_when_bundled_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime_assets, "base_dir", lambda: tmp_path / "runtime-base")
    payload = b"archive"
    target = tmp_path / "src.zip"
    calls: list[tuple[str, str]] = []

    def fake_download(
        url: str, dest: Path, size: int, *, expected_sha256: str, cancel: threading.Event
    ) -> None:
        calls.append((url, expected_sha256))
        dest.write_bytes(payload)

    monkeypatch.setattr(runtime_assets, "download_file", fake_download)
    result = runtime_assets.materialize_archive(
        "src.zip", target, len(payload), _sha(payload),
        ["https://example.invalid/src.zip"], threading.Event(),
    )
    assert result == target
    assert calls == [("https://example.invalid/src.zip", _sha(payload))]
