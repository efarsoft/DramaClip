"""运行时离线清单与网盘打包脚本：统一形状、逐文件校验、目录产物可对账。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from dramaclip.infra.model_manager import runtime_manifest as rm


def _script(repo_root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "package_runtime_netdisk_under_test",
        repo_root / "scripts" / "package_runtime_netdisk.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _tiny_manifest(tmp_path: Path, payload: bytes = b"runtime-archive") -> dict[str, Any]:
    source = tmp_path / "bin.zip"
    source.write_bytes(payload)
    return {
        "schema_version": rm.SCHEMA_VERSION,
        "component": "audio.cpp",
        "version": "v-test",
        "variant": "cuda124",
        "requires": {"vendor": "nvidia"},
        "files": [
            {
                "filename": "bin.zip",
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        ],
    }


def test_builtin_manifests_cover_both_runtimes() -> None:
    items = rm.manifests()
    assert {item["component"] for item in items} == {"audio.cpp", "llama.cpp"}
    assert len(items) == len(rm.variants("audio.cpp")) + len(rm.variants("llama.cpp"))
    for item in items:
        rm.validate_manifest(item)
        assert item["files"]
        assert all(len(entry["sha256"]) == 64 for entry in item["files"])
    audio_cuda = rm.manifest_for("audio.cpp", "cuda124")
    assert audio_cuda["requires"]["min_driver_cuda"] == "12.0"
    assert rm.manifest_for("llama.cpp", "cpu")["requires"] == {}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema_version": 99}, "版本"),
        ({"component": ""}, "component"),
        ({"variant": "cpu", "files": []}, "文件列表"),
        (
            {
                "variant": "cpu",
                "files": [{"filename": "../bin.zip", "size": 1, "sha256": "0" * 64}],
            },
            "文件名",
        ),
        (
            {"variant": "cpu", "files": [{"filename": "bin.zip", "size": 0, "sha256": "0" * 64}]},
            "字节数",
        ),
        (
            {"variant": "cpu", "files": [{"filename": "bin.zip", "size": 1, "sha256": "bad"}]},
            "SHA256",
        ),
    ],
)
def test_validate_manifest_rejects_broken_shape(change: dict[str, Any], message: str) -> None:
    base: dict[str, Any] = {
        "schema_version": rm.SCHEMA_VERSION,
        "component": "llama.cpp",
        "version": "b1",
        "variant": "cpu",
        "requires": {},
        "files": [{"filename": "bin.zip", "size": 1, "sha256": "0" * 64}],
    }
    base.update(change)
    with pytest.raises(ValueError, match=message):
        rm.validate_manifest(base)


def test_verify_directory_checks_size_and_sha(tmp_path: Path) -> None:
    manifest = _tiny_manifest(tmp_path)
    assert rm.verify_directory(tmp_path, manifest) == [tmp_path / "bin.zip"]

    (tmp_path / "bin.zip").write_bytes(b"runtime-archiveX")
    with pytest.raises(ValueError, match="字节数不匹配"):
        rm.verify_directory(tmp_path, manifest)

    bad = _tiny_manifest(tmp_path, b"different-size!")
    bad["files"][0]["size"] = len(b"different-size!")
    bad["files"][0]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="SHA256 不匹配"):
        rm.verify_directory(tmp_path, bad)


def test_package_writes_layout_and_manifests(
    repo_root: Path, tmp_path: Path
) -> None:
    script = _script(repo_root)
    source = tmp_path / "source"
    source.mkdir()
    manifest = _tiny_manifest(source)
    output = tmp_path / "out"

    summary = script.package(source, output, manifests=[manifest])

    variant_dir = output / "audio.cpp" / "cuda124"
    assert (variant_dir / "bin.zip").read_bytes() == b"runtime-archive"
    assert not (output / "audio.cpp" / "v-test").exists()
    saved = json.loads((variant_dir / "manifest.json").read_text(encoding="utf-8"))
    assert saved == manifest
    root = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert root["manifests"] == [{
        "component": "audio.cpp",
        "version": "v-test",
        "variant": "cuda124",
        "path": "audio.cpp/cuda124/manifest.json",
    }]
    assert "audio.cpp/cuda124/" in (output / "README.txt").read_text(encoding="utf-8")
    files_text = (output / "files.txt").read_text(encoding="utf-8")
    assert manifest["files"][0]["sha256"] in files_text
    assert summary["files"] == 1
    resolved_dir, archives = rm.resolve_import_archives(output, manifest)
    assert resolved_dir == variant_dir
    assert archives == [variant_dir / "bin.zip"]


def _make_zip(path: Path, entries: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    data = buf.getvalue()
    path.write_bytes(data)
    return data


def _import_fixture(tmp_path: Path) -> tuple[dict[str, Any], Path]:
    source = tmp_path / "offline"
    source.mkdir()
    files: list[dict[str, Any]] = []
    specs = {
        "bin.zip": {"pkg/audiocpp_server.exe": b"MZ server", "pkg/audiocpp_cli.exe": b"MZ cli"},
        "cudart.zip": {"pkg/model_specs/cpu.json": b"{}"},
    }
    for name, entries in specs.items():
        payload = _make_zip(source / name, entries)
        files.append({
            "filename": name,
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    manifest = {
        "schema_version": rm.SCHEMA_VERSION,
        "component": "audio.cpp",
        "version": "v-test",
        "variant": "cpu",
        "requires": {},
        "files": files,
    }
    (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest, source


def test_install_local_verifies_and_replaces_tool_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.infra.model_manager import audio_assets

    manifest, source = _import_fixture(tmp_path)
    monkeypatch.setattr(rm, "manifest_for", lambda _component, _variant: manifest)
    data_dir = tmp_path / "data"
    old_dir = audio_assets.tool_dir(data_dir)
    old_dir.mkdir(parents=True)
    (old_dir / "old.txt").write_text("old", encoding="utf-8")

    result = rm.install_local(
        data_dir, component="audio.cpp", variant="cpu", source=source
    )

    assert result["variant"] == "cpu" and result["tag"] == "v-test"
    assert audio_assets.installed(data_dir)
    assert not (audio_assets.tool_dir(data_dir) / "old.txt").exists()
    assert audio_assets.marker_state(data_dir)["variant"] == "cpu"


def test_install_local_rejects_wrong_variant_and_missing_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, source = _import_fixture(tmp_path)
    monkeypatch.setattr(rm, "manifest_for", lambda _component, _variant: manifest)
    wrong = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    wrong["variant"] = "vulkan"
    (source / "manifest.json").write_text(json.dumps(wrong), encoding="utf-8")

    with pytest.raises(ValueError, match="当前机器应使用 cpu，你选择的是 vulkan"):
        rm.install_local(tmp_path / "data", component="audio.cpp", variant="cpu", source=source)

    (source / "manifest.json").unlink()
    with pytest.raises(ValueError, match="缺少 manifest.json"):
        rm.install_local(tmp_path / "data", component="audio.cpp", variant="cpu", source=source)


def test_install_local_single_zip_requires_siblings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, source = _import_fixture(tmp_path)
    monkeypatch.setattr(rm, "manifest_for", lambda _component, _variant: manifest)
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "bin.zip").write_bytes((source / "bin.zip").read_bytes())
    with pytest.raises(ValueError, match="缺少文件：cudart.zip"):
        rm.install_local(
            tmp_path / "data", component="audio.cpp", variant="cpu", source=alone / "bin.zip"
        )


def test_package_refuses_mismatch_without_writing(
    repo_root: Path, tmp_path: Path
) -> None:
    script = _script(repo_root)
    source = tmp_path / "source"
    source.mkdir()
    manifest = _tiny_manifest(source)
    (source / "bin.zip").write_bytes(b"tampered")
    output = tmp_path / "out"

    with pytest.raises(ValueError, match="字节数不匹配"):
        script.package(source, output, manifests=[manifest])
    assert not output.exists()

def test_ensure_bundled_installs_cpu_base_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.infra.model_manager import audio_assets

    manifest, source = _import_fixture(tmp_path)
    monkeypatch.setattr(rm, "manifest_for", lambda _component, _variant: manifest)
    resource_root = tmp_path / "resources"
    bundled = rm.bundled_source(resource_root, "audio.cpp")
    bundled.parent.mkdir(parents=True)
    source.rename(bundled)

    data_dir = tmp_path / "data"
    result = rm.ensure_bundled(data_dir, "audio.cpp", resources_dir=resource_root)

    assert result is not None and result["variant"] == rm.BUNDLED_VARIANT
    assert "内置" in result["variant_reason"]
    assert audio_assets.installed(data_dir)
    assert rm.ensure_bundled(data_dir, "audio.cpp", resources_dir=resource_root) is None


def test_ensure_bundled_does_not_overwrite_installed_variant(tmp_path: Path) -> None:
    from dramaclip.infra.model_manager import audio_assets

    data_dir = tmp_path / "data"
    tool = audio_assets.tool_dir(data_dir)
    tool.mkdir(parents=True)
    (tool / "audiocpp_server.exe").write_bytes(b"MZ")
    (tool / "audiocpp_cli.exe").write_bytes(b"MZ")
    (tool / "audio.cpp.asset.json").write_text(
        json.dumps({"tag": "v-test", "variant": "cuda124", "files": []}), encoding="utf-8"
    )
    resources = tmp_path / "resources"
    (resources / "runtimes" / "audio.cpp").mkdir(parents=True)
    (resources / "runtimes" / "audio.cpp" / "manifest.json").write_text("{}", encoding="utf-8")

    assert rm.ensure_bundled(data_dir, "audio.cpp", resources_dir=resources) is None
    assert audio_assets.marker_state(data_dir)["variant"] == "cuda124"
