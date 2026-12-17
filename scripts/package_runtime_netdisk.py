"""生成运行时网盘离线包目录（audio.cpp / llama.cpp 各版本、各变体）。

读取应用内置的运行时清单，校验本地已有归档的文件名、字节数与 SHA256，
按组件/版本/变体复制到输出目录并写入每层 manifest.json、根 manifest.json、
README.txt 与 files.txt，供人工上传网盘后给用户离线导入。

用法：
    python scripts/package_runtime_netdisk.py --source-dir D:/runtimes --output D:/DramaClip-runtimes
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = REPO_ROOT / "service"
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from dramaclip.infra.model_manager import runtime_manifest as rm  # noqa: E402


def _source_path(source_dir: Path, manifest: dict[str, Any], filename: str) -> Path | None:
    component = manifest["component"]
    version = manifest["version"]
    variant = manifest["variant"]
    candidates = (
        source_dir / filename,
        source_dir / component / version / variant / filename,
        source_dir / component / filename,
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def _relative_path(manifest: dict[str, Any], filename: str) -> str:
    return "/".join((
        manifest["component"],
        manifest["version"],
        manifest["variant"],
        filename,
    ))


def _collect(
    source_dir: Path, selected: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], Path]]]:
    problems: list[str] = []
    copies: list[tuple[dict[str, Any], Path]] = []
    for manifest in selected:
        for entry in manifest["files"]:
            path = _source_path(source_dir, manifest, entry["filename"])
            if path is None:
                problems.append(f"缺少文件：{_relative_path(manifest, entry['filename'])}")
                continue
            try:
                rm.verify_file(path, entry)
            except ValueError as exc:
                problems.append(f"{manifest['component']} {manifest['variant']}：{exc}")
                continue
            copies.append((manifest, path))
    if problems:
        raise ValueError("离线包校验失败：\n" + "\n".join(problems))
    return selected, copies


def _readme(selected: list[dict[str, Any]]) -> str:
    lines = [
        "DramaClip 运行时离线包",
        "",
        "按当前机器的显卡与驱动只下载需要的那一档，把对应变体目录里的归档全部下载下来，",
        "在应用「运行环境」页选择本地文件导入即可。不要改动文件名。",
        "",
        "目录说明：",
        "<组件>/<版本>/<变体>/ 下是该变体需要的归档与 manifest.json。",
        "根目录 files.txt 列出全部文件的 SHA256 与字节数，可用于核对下载完整性。",
        "",
        "本次打包内容：",
    ]
    for manifest in selected:
        path = f"{manifest['component']}/{manifest['version']}/{manifest['variant']}/"
        names = "、".join(entry["filename"] for entry in manifest["files"])
        lines.append(f"- {path}：{names}")
    return "\n".join(lines) + "\n"


def package(
    source_dir: Path,
    output_dir: Path,
    *,
    manifests: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """校验并生成离线包目录；任一文件不合格时不写输出。"""
    selected = [
        rm.validate_manifest(item)
        for item in (manifests if manifests is not None else rm.manifests())
    ]
    if not selected:
        raise ValueError("没有可打包的运行时清单")
    _collect(source_dir, selected)

    output_dir.mkdir(parents=True, exist_ok=True)
    file_lines: list[str] = []
    root_entries: list[dict[str, str]] = []
    total_files = 0
    for manifest in selected:
        component = manifest["component"]
        version = manifest["version"]
        variant = manifest["variant"]
        target = output_dir / component / version / variant
        target.mkdir(parents=True, exist_ok=True)
        for entry in manifest["files"]:
            source = _source_path(source_dir, manifest, entry["filename"])
            if source is None:
                raise AssertionError("校验后源文件消失")
            shutil.copy2(source, target / entry["filename"])
            rel = _relative_path(manifest, entry["filename"])
            file_lines.append(f"{entry['sha256']}  {entry['size']:>12}  {rel}")
            total_files += 1
        (target / "manifest.json").write_text(rm.dump_manifest(manifest), encoding="utf-8")
        root_entries.append({
            "component": component,
            "version": version,
            "variant": variant,
            "path": f"{component}/{version}/{variant}/manifest.json",
        })

    root_manifest = {
        "schema_version": rm.SCHEMA_VERSION,
        "manifests": root_entries,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(root_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "README.txt").write_text(_readme(selected), encoding="utf-8")
    (output_dir / "files.txt").write_text("\n".join(file_lines) + "\n", encoding="utf-8")
    return {
        "output_dir": str(output_dir),
        "manifests": len(selected),
        "files": total_files,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成运行时网盘离线包")
    parser.add_argument("--source-dir", type=Path, required=True, help="存放归档的本地目录")
    parser.add_argument("--output", type=Path, required=True, help="离线包输出目录")
    parser.add_argument(
        "--component", action="append", choices=rm.COMPONENTS, help="只打包指定组件（可重复）"
    )
    parser.add_argument("--variant", action="append", help="只打包指定变体（可重复）")
    args = parser.parse_args(argv)

    selected: list[dict[str, Any]] = []
    for component in (args.component or list(rm.COMPONENTS)):
        for variant in rm.variants(component):
            if args.variant and variant not in args.variant:
                continue
            selected.append(rm.manifest_for(component, variant))
    if not selected:
        print("没有匹配的运行时清单", file=sys.stderr)
        return 2
    try:
        summary = package(args.source_dir, args.output, manifests=selected)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"[runtime-netdisk] 已生成：{summary['output_dir']}"
        f"（{summary['manifests']} 个变体，{summary['files']} 个归档）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())