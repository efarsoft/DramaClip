"""准备随安装包分发的 CPU 基础版运行时归档。

把 audio.cpp 与 llama.cpp 的 CPU 变体归档下载到 ``resources/runtimes/<component>/``，
并写入与运行时导入共用格式的 manifest.json；安装包只随包 CPU 基础版，
GPU 变体仍由应用内按显卡下载或离线导入。

用法：service/.venv/Scripts/python.exe scripts/prepare-bundled-runtimes.py
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "service"))

from dramaclip.infra.model_manager import runtime_manifest  # noqa: E402
from dramaclip.infra.model_manager.fetch import download_file  # noqa: E402


def _module(component: str):
    return runtime_manifest._module(component)  # noqa: SLF001 - 与导入链共用同一张表


def prepare(target_root: Path, *, components: tuple[str, ...] | None = None) -> list[Path]:
    """下载并校验各组件 CPU 变体归档，返回落盘路径列表；已存在且匹配则跳过下载。"""
    names = components if components is not None else runtime_manifest.COMPONENTS
    prepared: list[Path] = []
    for component in names:
        manifest = runtime_manifest.manifest_for(component, runtime_manifest.BUNDLED_VARIANT)
        directory = target_root / component
        directory.mkdir(parents=True, exist_ok=True)
        module = _module(component)
        for entry in manifest["files"]:
            name = entry["filename"]
            path = directory / name
            if path.is_file():
                try:
                    runtime_manifest.verify_file(path, entry)
                except ValueError:
                    path.unlink()
            if not path.is_file():
                last: Exception | None = None
                for url in module._sources_for(name):  # noqa: SLF001 - 与在线安装同源
                    try:
                        download_file(
                            url,
                            path,
                            entry["size"],
                            expected_sha256=entry["sha256"],
                            cancel=threading.Event(),
                        )
                        last = None
                        break
                    except Exception as exc:  # noqa: BLE001 - 逐个源降级
                        last = exc
                if last is not None:
                    raise RuntimeError(f"{component}/{name} 下载失败: {last}") from last
            runtime_manifest.verify_file(path, entry)
            prepared.append(path)
        manifest_path = directory / "manifest.json"
        manifest_path.write_text(
            runtime_manifest.dump_manifest(manifest), encoding="utf-8"
        )
        prepared.append(manifest_path)
    return prepared


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(REPO / "resources" / "runtimes"),
        help="输出目录（默认 resources/runtimes）",
    )
    args = parser.parse_args()
    paths = prepare(Path(args.out))
    for path in paths:
        print(f"[bundled-runtime] {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())