#!/usr/bin/env python3
"""DramaClip 开发环境体检：把“代码失败”和“环境没准备好”分开。

用法（仓库根目录）：
    service\\.venv\\Scripts\\python.exe scripts\\doctor.py
    python scripts\\doctor.py --allow-system-python --skip-desktop   # CI 服务端

只读检查，不安装、不修改任何东西。缺必需项时退出码 1。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "service"
EXPECTED_PACKAGE = SERVICE / "dramaclip"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = (proc.stdout or proc.stderr).strip().splitlines()
    return proc.returncode == 0, output[0] if output else ""


def _check_python() -> list[Check]:
    checks = [
        Check(
            "python",
            sys.version_info >= (3, 12),
            f"{sys.version.split()[0]} ({sys.executable})",
        )
    ]
    package = importlib.util.find_spec("dramaclip")
    origin = Path(package.origin).resolve() if package and package.origin else None
    checks.append(
        Check(
            "editable package",
            origin is not None and EXPECTED_PACKAGE in origin.parents,
            str(origin) if origin else "未安装 dramaclip（先 pip install -e service[dev]）",
        )
    )
    for module, label in (
        ("pydantic", "pydantic"),
        ("cryptography", "cryptography"),
        ("pypinyin", "pypinyin"),
    ):
        checks.append(Check(label, importlib.util.find_spec(module) is not None, "可导入"))
    for module, label in (("pytest", "pytest"), ("ruff", "ruff"), ("mypy", "mypy")):
        checks.append(
            Check(
                f"dev/{label}",
                importlib.util.find_spec(module) is not None,
                "可导入" if importlib.util.find_spec(module) else "缺 dev extra",
                required=False,
            )
        )
    return checks


def _check_venv() -> list[Check]:
    cfg = SERVICE / ".venv" / "pyvenv.cfg"
    if not cfg.exists():
        return [Check("venv", False, f"未找到 {cfg}（先跑 npm run bootstrap）")]
    home = ""
    for line in cfg.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("home ="):
            home = line.split("=", 1)[1].strip()
            break
    return [
        Check(
            "venv",
            sys.prefix != sys.base_prefix,
            "当前解释器在 venv 内" if sys.prefix != sys.base_prefix else "当前是系统 Python",
        ),
        Check(
            "venv home",
            bool(home) and Path(home, "python.exe" if os.name == "nt" else "bin/python").exists(),
            home or "pyvenv.cfg 缺 home",
        ),
    ]


def _check_media() -> list[Check]:
    checks = []
    bundled = ROOT / "resources" / "ffmpeg"
    for exe in ("ffmpeg", "ffprobe"):
        path = shutil.which(exe)
        if path is None:
            candidate = bundled / f"{exe}.exe"
            if candidate.exists():
                ok, detail = _run([str(candidate), "-version"])
                checks.append(Check(exe, ok, f"随包资源 {candidate}"))
                continue
            checks.append(Check(exe, False, f"PATH 与 {bundled} 都找不到 {exe}"))
            continue
        ok, detail = _run([exe, "-version"])
        checks.append(Check(exe, bool(path) and ok, detail))
    return checks


def _missing_node_deps() -> list[str]:
    """按 npm 的解析顺序逐个依赖找：先工作区自己的 node_modules，再仓库根。

    不能拿「desktop/node_modules 存不存在」当判据。依赖能全部提升到仓库根时，全新
    ``npm ci`` 根本不建这个目录——它只在版本冲突有残留、或跑过测试留下 vitest 缓存
    时才出现。CI 的 runner 上 doctor 排在测试之前跑，按目录存在性判就是必红，而本机
    因为跑过测试一直是绿的（2026-12-08 在全新检出上复现实锤）。
    """
    folders = (ROOT / "desktop", ROOT)
    wanted: set[str] = set()
    for folder in folders:
        manifest = folder / "package.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for section in ("dependencies", "devDependencies"):
                wanted.update(data.get(section) or {})
    missing = []
    for name in sorted(wanted):
        package = "/".join(name.split("/")[:2]) if name.startswith("@") else name.split("/")[0]
        if not any((folder / "node_modules" / package).is_dir() for folder in folders):
            missing.append(name)
    return missing


def _check_desktop() -> list[Check]:
    checks = []
    node = shutil.which("node")
    if node:
        ok, version = _run([node, "--version"])
    else:
        ok, version = False, "PATH 找不到 node"
    checks.append(Check("node", ok and _version_at_least(version, 20), version))
    npm = shutil.which("npm")
    if npm:
        ok, version = _run([npm, "--version"])
    else:
        ok, version = False, "PATH 找不到 npm"
    checks.append(Check("npm", ok, version))
    missing = _missing_node_deps()
    checks.append(
        Check(
            "node_modules",
            not missing,
            "已安装" if not missing else f"缺依赖 {', '.join(missing[:4])}，先 npm ci",
        )
    )
    return checks


def _version_at_least(version: str, minimum: int) -> bool:
    digits = version.lstrip("v").split(".")
    return bool(digits) and digits[0].isdigit() and int(digits[0]) >= minimum


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DramaClip 开发环境体检")
    parser.add_argument("--allow-system-python", action="store_true", help="CI 里允许系统 Python")
    parser.add_argument("--skip-python", action="store_true")
    parser.add_argument("--skip-desktop", action="store_true")
    parser.add_argument("--skip-media", action="store_true")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    args = parser.parse_args(argv)

    checks: list[Check] = []
    if not args.skip_python:
        checks.extend(_check_python())
        if not args.allow_system_python:
            checks.extend(_check_venv())
    if not args.skip_media:
        checks.extend(_check_media())
    if not args.skip_desktop:
        checks.extend(_check_desktop())

    failed = [item for item in checks if item.required and not item.ok]
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "checks": [item.__dict__ for item in checks],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for item in checks:
            mark = "PASS" if item.ok else ("FAIL" if item.required else "WARN")
            print(f"[{mark}] {item.name}: {item.detail}")
        print(f"\n{len(checks)} 项，必需失败 {len(failed)} 项")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
