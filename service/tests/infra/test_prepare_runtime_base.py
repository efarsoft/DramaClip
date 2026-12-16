"""构建期基础运行资源准备脚本：只产 uv/Python/源码，不夹带 GPU 变体。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _script(repo_root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "prepare_runtime_base_under_test", repo_root / "scripts" / "prepare-runtime-base.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_prepare_writes_manifest_without_gpu_payload(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(repo_root)
    monkeypatch.setattr(script, "OUT", tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(script, "_ensure_uv", lambda _force: calls.append("uv"))
    monkeypatch.setattr(script, "_ensure_python", lambda _uv, _force: calls.append("python"))
    monkeypatch.setattr(script, "_ensure_archive", lambda name, *_args: calls.append(name))

    script.prepare()

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert calls == [
        "uv", "python", "indextts-src.zip", "cosyvoice-src.zip", "matcha.tar.gz", "acestep-src.zip",
    ]
    assert (tmp_path / "uv-LICENSE-MIT").is_file()
    assert (tmp_path / "uv-LICENSE-APACHE").is_file()
    assert manifest["gpu_runtime"] == "separate-download"
    assert set(manifest["archives"]) == {
        "indextts-src.zip", "cosyvoice-src.zip", "matcha.tar.gz", "acestep-src.zip",
    }


def test_ensure_archive_reuses_valid_file_and_replaces_bad_hash(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(repo_root)
    monkeypatch.setattr(script, "OUT", tmp_path)
    target = tmp_path / "archives" / "src.zip"
    target.parent.mkdir(parents=True)
    payload = b"archive"
    target.write_bytes(payload)
    digest = script._sha256(target)

    script._ensure_archive("src.zip", ["https://example.invalid"], len(payload), digest)
    assert target.read_bytes() == payload

    target.write_bytes(b"bad")
    fetched: list[str] = []

    def fake_fetch(
        _sources: list[str], dest: Path, _size: int, _cancel: object, expected_sha256: str = ""
    ) -> None:
        fetched.append(expected_sha256)
        dest.write_bytes(payload)

    monkeypatch.setattr(script.tts_runtime, "_fetch_first", fake_fetch)
    script._ensure_archive("src.zip", ["https://example.invalid"], len(payload), digest)
    assert fetched == [digest]
    assert target.read_bytes() == payload
