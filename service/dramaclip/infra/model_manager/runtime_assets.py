"""安装包内置的基础运行资源解析。

只包含 uv、独立 Python 3.11 与源码归档；torch/CUDA/XPU 等按机器单独下载。
资源缺失或校验失败时返回 None，调用方回退到原有下载链。
"""

from __future__ import annotations

import hashlib
import shutil
import threading
import zipfile
from pathlib import Path

from dramaclip.infra.model_manager.fetch import download_file, require_sha256
from dramaclip.infra.paths import resolve_resources_dir

_CHUNK = 1 << 20


def base_dir() -> Path:
    return resolve_resources_dir() / "runtime-base"


def bundled_uv() -> Path | None:
    path = base_dir() / "uv.exe"
    return path if path.is_file() and path.stat().st_size > 0 else None


def bundled_python() -> Path | None:
    root = base_dir() / "python"
    for path in (root / "python.exe", *sorted(root.glob("*/python.exe"))):
        if path.is_file():
            return path
    return None


def ensure_python(target_root: Path) -> Path | None:
    """把内置 Python 复制到数据目录，避免 venv 绑定安装目录导致升级后失效。"""
    source = bundled_python()
    if source is None:
        return None
    target = target_root / "python.exe"
    if target.is_file():
        return target
    target_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source.parent, target_root, dirs_exist_ok=True)
    return target if target.is_file() else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bundled_archive(name: str, expected_size: int, expected_sha256: str) -> Path | None:
    path = base_dir() / "archives" / name
    if not path.is_file() or path.stat().st_size != expected_size:
        return None
    if expected_sha256 and _sha256(path) != expected_sha256.strip().lower():
        return None
    return path


def copy_bundled_uv(target: Path) -> bool:
    source = bundled_uv()
    if source is None:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return True


def ensure_uv(
    target: Path,
    sources: list[str],
    size: int,
    sha256: str,
    cancel: threading.Event,
) -> None:
    """准备 uv.exe：内置优先，缺失才下载并解包。"""
    if target.is_file():
        return
    if copy_bundled_uv(target):
        return
    archive = materialize_archive(
        "uv.zip", target.with_name("uv.zip"), size, sha256, sources, cancel
    )
    with zipfile.ZipFile(archive) as zf:
        for item in zf.namelist():
            if item.endswith("uv.exe"):
                target.write_bytes(zf.read(item))
                break
    if archive == target.with_name("uv.zip"):
        archive.unlink(missing_ok=True)
    if not target.is_file():
        raise RuntimeError("uv.exe 解包失败")


def materialize_archive(
    name: str,
    target: Path,
    size: int,
    sha256: str,
    sources: list[str],
    cancel: threading.Event,
) -> Path:
    """优先用安装包内置归档；缺失/损坏才走原下载源。"""
    bundled = bundled_archive(name, size, sha256)
    if bundled is not None:
        return bundled
    if (
        target.is_file()
        and target.stat().st_size == size
        and (not sha256 or _sha256(target) == sha256.strip().lower())
    ):
        return target
    digest = require_sha256(sha256, label=name)
    last: Exception | None = None
    for url in sources:
        if cancel.is_set():
            raise RuntimeError("已取消")
        try:
            download_file(url, target, size, expected_sha256=digest, cancel=cancel)
            return target
        except Exception as exc:  # noqa: BLE001 - 多源容错
            last = exc
    raise RuntimeError(f"全部源下载失败: {last}") from last
