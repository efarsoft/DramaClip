"""准备安装包内置的基础运行资源（无 GPU 驱动、无 torch 轮）。

构建期下载并校验 uv、Python 3.11 与源码归档；用户安装时只访问国内 PyPI/ModelScope。
产物：resources/runtime-base/{uv.exe,python/,archives/,manifest.json}。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = REPO_ROOT / "service"
OUT = REPO_ROOT / "resources" / "runtime-base"
LICENSES = REPO_ROOT / "scripts" / "runtime-base-licenses"
sys.path.insert(0, str(SERVICE_DIR))

from dramaclip.infra.model_manager import music_runtime, tts_runtime, uv_sources

_PYTHON_VERSION = "3.11.13"
_UV_VERSION = "0.8.4"


def _run(cmd: list[str], *, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, encoding="utf-8", errors="replace",
        timeout=timeout, check=False,
    )


def _ensure_uv(force: bool = False) -> None:
    uv = OUT / "uv.exe"
    if uv.is_file() and not force:
        probe = _run([str(uv), "--version"], timeout=30)
        if probe.returncode == 0 and _UV_VERSION in probe.stdout:
            return
    archive = OUT / "uv.zip"
    tts_runtime._fetch_first(
        tts_runtime._UV_SOURCES, archive, tts_runtime._UV_ZIP_SIZE, threading.Event(),
        expected_sha256=tts_runtime._UV_ZIP_SHA256,
    )
    with zipfile.ZipFile(archive) as zf:
        for item in zf.namelist():
            if item.endswith("uv.exe"):
                uv.write_bytes(zf.read(item))
                break
    archive.unlink(missing_ok=True)
    if not uv.is_file():
        raise RuntimeError("uv.exe 解包失败")


def _python_exe() -> Path | None:
    root = OUT / "python"
    for path in (root / "python.exe", *sorted(root.glob("*/python.exe"))):
        if path.is_file():
            return path
    return None


def _ensure_python(uv: Path, force: bool = False) -> None:
    py = _python_exe()
    if py is not None and not force:
        probe = _run([str(py), "-c", "import sys; print(sys.version_info[:2])"], timeout=30)
        if probe.returncode == 0 and "(3, 11)" in probe.stdout:
            return
    last = ""
    for mirror in uv_sources._PYTHON_MIRRORS:
        result = _run([
            str(uv), "python", "install", _PYTHON_VERSION,
            "--install-dir", str(OUT / "python"), "--mirror", mirror,
        ])
        if result.returncode == 0 and _python_exe() is not None:
            return
        last = (result.stderr or result.stdout)[-500:]
    raise RuntimeError(f"Python {_PYTHON_VERSION} 准备失败（已尝试所有镜像）：{last}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_archive(name: str, sources: list[str], size: int, sha256: str) -> None:
    target = OUT / "archives" / name
    if target.is_file() and target.stat().st_size == size and _sha256(target) == sha256:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tts_runtime._fetch_first(
        sources, target, size, threading.Event(), expected_sha256=sha256,
    )


def _ensure_licenses() -> None:
    for name in ("uv-LICENSE-MIT", "uv-LICENSE-APACHE"):
        shutil.copy2(LICENSES / name, OUT / name)


def prepare(force: bool = False) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if force and OUT.exists():
        shutil.rmtree(OUT)
        OUT.mkdir(parents=True, exist_ok=True)
    _ensure_uv(force)
    uv = OUT / "uv.exe"
    _ensure_python(uv, force)
    archives = (
        ("indextts-src.zip", tts_runtime._INDEXTTS_SOURCES, tts_runtime._INDEXTTS_ZIP_SIZE, tts_runtime._INDEXTTS_ZIP_SHA256),
        ("cosyvoice-src.zip", tts_runtime._COSYVOICE_SOURCES, tts_runtime._COSYVOICE_ZIP_SIZE, tts_runtime._COSYVOICE_ZIP_SHA256),
        ("matcha.tar.gz", tts_runtime._MATCHA_SOURCES, tts_runtime._MATCHA_TGZ_SIZE, tts_runtime._MATCHA_TGZ_SHA256),
        ("acestep-src.zip", music_runtime._ACESTEP_SOURCES, music_runtime._ACESTEP_ZIP_SIZE, music_runtime._ACESTEP_ZIP_SHA256),
    )
    for args in archives:
        _ensure_archive(*args)
    _ensure_licenses()
    manifest = {
        "uv": _UV_VERSION,
        "python": _PYTHON_VERSION,
        "archives": {name: {"size": size, "sha256": sha} for name, _s, size, sha in archives},
        "gpu_runtime": "separate-download",
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(f"[runtime-base] 已准备：{OUT}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="重新下载全部基础资源")
    args = parser.parse_args()
    prepare(args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
