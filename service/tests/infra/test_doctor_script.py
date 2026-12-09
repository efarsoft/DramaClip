"""scripts/doctor.py 的桌面依赖体检：按 npm 的解析顺序找依赖，不按某个目录存不存在。

旧判据要求 desktop/node_modules 存在。依赖能全部提升到仓库根时，全新 npm ci 不建这个
目录（它只在版本冲突有残留或 vitest 留下缓存时才出现），而 CI 上 doctor 排在测试之前
——于是桌面前端 job 在全新 runner 上必红，本机因为跑过测试一直是绿的。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

_REPO = Path(__file__).resolve().parents[3]
_SCRIPT = _REPO / "scripts" / "doctor.py"

_DESKTOP = {
    "dependencies": ["antd", "@dramaclip/protocol"],
    "devDependencies": ["vite", "vitest"],
}
_ALL = ["@dramaclip/protocol", "antd", "vite", "vitest"]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("doctor_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 解析注解时要回查 sys.modules
    spec.loader.exec_module(module)
    return module


def _doctor(root: Path, installed: list[str]) -> ModuleType:
    """在 root 下摆一份 desktop/package.json 与若干 node_modules 目录，再问 doctor。"""
    module = _load()
    manifest = root / "desktop" / "package.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps({section: {name: "*" for name in names} for section, names in _DESKTOP.items()}),
        encoding="utf-8",
    )
    for rel in installed:
        (root / rel).mkdir(parents=True)
    module.ROOT = root
    return module


def test_fully_hoisted_install_passes_without_a_workspace_node_modules(tmp_path: Path) -> None:
    """全新 npm ci 的形态：依赖全在仓库根，desktop/node_modules 根本不存在。"""
    doctor = _doctor(tmp_path, [f"node_modules/{name}" for name in _ALL])
    assert doctor._missing_node_deps() == []


def test_dep_nested_in_the_workspace_counts_too(tmp_path: Path) -> None:
    doctor = _doctor(
        tmp_path,
        ["node_modules/antd", "node_modules/@dramaclip/protocol", "node_modules/vite",
         "desktop/node_modules/vitest"],
    )
    assert doctor._missing_node_deps() == []


def test_nothing_installed_names_the_missing_packages(tmp_path: Path) -> None:
    doctor = _doctor(tmp_path, [])
    assert doctor._missing_node_deps() == _ALL


def test_one_missing_package_is_reported_by_name(tmp_path: Path) -> None:
    doctor = _doctor(
        tmp_path,
        ["node_modules/antd", "node_modules/@dramaclip/protocol", "node_modules/vitest"],
    )
    assert doctor._missing_node_deps() == ["vite"]


def test_a_cache_directory_alone_does_not_count_as_installed(tmp_path: Path) -> None:
    """旧判据的病根：只有 vitest 缓存的 desktop/node_modules 曾被当成「依赖已装」。"""
    doctor = _doctor(tmp_path, ["desktop/node_modules/.vite"])
    assert doctor._missing_node_deps() == _ALL


@pytest.mark.skipif(
    not (_REPO / "node_modules").is_dir(),
    reason="本机没跑过 npm ci（CI 的服务端 job 不装桌面依赖）",
)
def test_this_checkout_passes_the_dependency_check() -> None:
    assert _load()._missing_node_deps() == []
