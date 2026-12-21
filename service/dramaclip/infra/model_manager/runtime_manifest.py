"""运行时离线分发清单：把 audio.cpp / llama.cpp 的资产表收成同一套 manifest 结构。

网盘离线包、本地导入与后续统一运行时目录共用这一份定义：

- ``manifest_for`` 从各组件资产表生成单变体清单（文件名、字节数、SHA256、适用条件）；
- ``validate_manifest`` 校验外部 manifest 的形状，坏清单在导入前即拒绝；
- ``verify_directory`` 对目录内的归档逐个核对文件名、字节数与 SHA256，全部通过才算可用。

清单只描述归档，不含任何下载地址；下载链仍由各组件自己的 ``install`` 负责。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from dramaclip.infra import gpu
from dramaclip.infra.model_manager import audio_assets, llama_assets

SCHEMA_VERSION = 1
COMPONENT_AUDIO = "audio.cpp"
COMPONENT_LLAMA = "llama.cpp"
COMPONENTS: tuple[str, ...] = (COMPONENT_AUDIO, COMPONENT_LLAMA)
#: 随安装包分发的基础变体；GPU 变体仍按显卡下载或离线导入。
BUNDLED_VARIANT = "cpu"

_CHUNK = 1 << 20

# 与各自 variant_for 的门槛保持一致；cpu / vulkan 无额外显卡前提。
_REQUIRES: dict[tuple[str, str], dict[str, Any]] = {
    (COMPONENT_AUDIO, "cuda124"): {
        "vendor": "nvidia",
        "min_driver_cuda": "12.0",
        "min_compute_cap": "6.1",
    },
    (COMPONENT_AUDIO, "cuda133"): {
        "vendor": "nvidia",
        "min_driver_cuda": "13.0",
        "min_compute_cap": "7.5",
    },
    (COMPONENT_LLAMA, "cuda124"): {
        "vendor": "nvidia",
        "min_driver_cuda": "12.0",
        "min_compute_cap": "5.0",
    },
    (COMPONENT_LLAMA, "cuda135"): {
        "vendor": "nvidia",
        "min_driver_cuda": "13.0",
        "min_compute_cap": "7.5",
    },
}


def components() -> tuple[str, ...]:
    return COMPONENTS


def variants(component: str) -> tuple[str, ...]:
    module = _module(component)
    return tuple(str(item) for item in module.variants())


def version_of(component: str) -> str:
    if component == COMPONENT_AUDIO:
        return audio_assets.AUDIOCPP_TAG
    if component == COMPONENT_LLAMA:
        return llama_assets.LLAMA_TAG
    raise ValueError(f"未知运行时组件：{component}")


def _module(component: str) -> Any:
    if component == COMPONENT_AUDIO:
        return audio_assets
    if component == COMPONENT_LLAMA:
        return llama_assets
    raise ValueError(f"未知运行时组件：{component}")


def manifest_for(component: str, variant: str) -> dict[str, Any]:
    """生成单组件单变体的离线清单（形状见规划文档 §4）。"""
    module = _module(component)
    assets = module.assets_for(variant)
    return {
        "schema_version": SCHEMA_VERSION,
        "component": component,
        "version": version_of(component),
        "variant": variant,
        "requires": dict(_REQUIRES.get((component, variant), {})),
        "files": [
            {"filename": name, "size": size, "sha256": sha}
            for name, size, sha in assets
        ],
    }


def manifests(component: str | None = None) -> list[dict[str, Any]]:
    """按组件/变体顺序返回全部内置清单（可限定单组件）。"""
    selected = (component,) if component is not None else COMPONENTS
    result: list[dict[str, Any]] = []
    for name in selected:
        for variant in variants(name):
            result.append(manifest_for(name, variant))
    return result


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def validate_manifest(data: Any) -> dict[str, Any]:
    """校验 manifest 形状；任一字段不合法抛 ValueError（消息可直接给用户看）。"""
    if not isinstance(data, dict):
        raise ValueError("运行时清单必须是 JSON 对象")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"不支持的运行时清单版本：{data.get('schema_version')!r}")
    for key in ("component", "version", "variant"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"运行时清单缺少 {key}")
    if not isinstance(data.get("requires", {}), dict):
        raise ValueError("运行时清单的 requires 必须是对象")
    files = data.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("运行时清单缺少文件列表")
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("运行时清单的文件项必须是对象")
        filename = entry.get("filename")
        if not isinstance(filename, str) or not filename or Path(filename).name != filename:
            raise ValueError(f"运行时清单文件名不合法：{filename!r}")
        size = entry.get("size")
        if not isinstance(size, int) or size <= 0:
            raise ValueError(f"运行时清单 {filename} 的字节数不合法")
        if not _is_sha256(entry.get("sha256")):
            raise ValueError(f"运行时清单 {filename} 的 SHA256 不合法")
    return data


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path, entry: dict[str, Any]) -> None:
    """核对单个归档：文件名、字节数、SHA256 全过才返回，否则抛 ValueError。"""
    if path.name != entry.get("filename"):
        raise ValueError(
            f"文件名不匹配：需要 {entry.get('filename')}，实际是 {path.name}"
        )
    if not path.is_file():
        raise ValueError(f"缺少文件：{path.name}")
    actual_size = path.stat().st_size
    if actual_size != entry.get("size"):
        raise ValueError(
            f"{path.name} 字节数不匹配：需要 {entry.get('size')}，实际 {actual_size}"
        )
    actual_sha = sha256_of(path)
    if actual_sha != str(entry.get("sha256", "")).lower():
        raise ValueError(f"{path.name} 的 SHA256 不匹配")


def verify_directory(directory: Path, manifest: dict[str, Any]) -> list[Path]:
    """按清单核对目录内全部归档，全部通过后返回对应路径列表。"""
    checked = validate_manifest(manifest)
    paths: list[Path] = []
    for entry in checked["files"]:
        path = directory / entry["filename"]
        verify_file(path, entry)
        paths.append(path)
    return paths


def dump_manifest(manifest: dict[str, Any]) -> str:
    return json.dumps(validate_manifest(manifest), ensure_ascii=False, indent=2) + "\n"


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"读取运行时清单失败：{path}（{exc}）") from exc
    return validate_manifest(data)


def variant_for_machine(component: str) -> str:
    """按当前显卡快照挑该组件应装的变体。"""
    snapshot = gpu.snapshot_sync()
    raw = snapshot.get("adapters") or []
    adapters = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    return str(
        _module(component).variant_for(
            adapters,
            str(snapshot.get("max_cuda_version") or ""),
            str(snapshot.get("compute_cap") or ""),
        )
    )


def _check_matches(expected: dict[str, Any], actual: dict[str, Any]) -> None:
    component = expected["component"]
    variant = expected["variant"]
    if actual["component"] != component:
        raise ValueError(
            f"清单组件不匹配：需要 {component}，所选清单是 {actual['component']}"
        )
    if actual["version"] != expected["version"]:
        raise ValueError(
            f"清单版本不匹配：当前应用需要 {expected['version']}，"
            f"所选清单是 {actual['version']}"
        )
    if actual["variant"] != variant:
        raise ValueError(
            f"当前机器应使用 {variant}，你选择的是 {actual['variant']}。"
            f"请下载 {component}/{expected['version']}/{variant}/ 下的文件。"
        )
    if actual["files"] != expected["files"]:
        raise ValueError("清单文件列表与内置清单不一致，拒绝导入")


def _resolve_directory_manifest(
    source: Path, expected: dict[str, Any]
) -> Path:
    manifest_path = source / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"目录内缺少 manifest.json：{source}")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"读取运行时清单失败：{manifest_path}（{exc}）") from exc
    if isinstance(raw, dict) and "manifests" in raw:
        entries = raw.get("manifests")
        if not isinstance(entries, list):
            raise ValueError("离线包根 manifest.json 的 manifests 必须是数组")
        component = expected["component"]
        variant = expected["variant"]
        matched = [
            item
            for item in entries
            if isinstance(item, dict)
            and item.get("component") == component
            and item.get("variant") == variant
        ]
        if not matched:
            available = sorted({
                f"{item.get('component')}/{item.get('variant')}"
                for item in entries
                if isinstance(item, dict) and item.get("component") == component
            })
            hint = f"（包内同组件变体：{'、'.join(available)}）" if available else ""
            raise ValueError(
                f"离线包清单里没有当前需要的 {component} {variant}{hint}。"
                f"当前机器应使用 {component}/{expected['version']}/{variant}/"
            )
        rel = matched[0].get("path")
        if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
            raise ValueError("离线包根 manifest.json 的条目缺少合法 path")
        variant_manifest_path = source / rel
        actual = load_manifest(variant_manifest_path)
        _check_matches(expected, actual)
        return variant_manifest_path.parent
    actual = validate_manifest(raw)
    _check_matches(expected, actual)
    return source


def resolve_import_archives(
    source: Path, manifest: dict[str, Any]
) -> tuple[Path, list[Path]]:
    """按内置清单校验本地选择（单个归档或目录），返回（归档目录, 归档路径）。

    目录必须带 manifest.json（单变体或离线包根清单）；单独选择一个归档时按内置
    清单在它所在目录找齐同变体其余归档。任一文件缺失/损坏/变体不符都直接报错。
    """
    expected = validate_manifest(manifest)
    source = Path(source)
    if not source.exists():
        raise ValueError(f"路径不存在：{source}")
    if source.is_file():
        names = {entry["filename"] for entry in expected["files"]}
        if source.name not in names:
            raise ValueError(
                f"文件名不属于当前变体 {expected['variant']}：{source.name}"
                f"（需要：{'、'.join(sorted(names))}）"
            )
        directory = source.parent
    elif source.is_dir():
        directory = _resolve_directory_manifest(source, expected)
    else:
        raise ValueError(f"路径不是文件或目录：{source}")
    archives = verify_directory(directory, expected)
    return directory, archives


def _marker_name(component: str) -> str:
    return "audio.cpp.asset.json" if component == COMPONENT_AUDIO else "llama.cpp.asset.json"


def bundled_source(resources_dir: Path, component: str) -> Path:
    """安装包内置 CPU 基础版归档目录（resources/runtimes/<component>/）。"""
    _module(component)
    return Path(resources_dir) / "runtimes" / component


def ensure_bundled(
    data_dir: Path,
    component: str,
    *,
    resources_dir: Path | None = None,
) -> dict[str, Any] | None:
    """首次启动时把安装包内置的 CPU 基础版解到工具目录。

    已装任何变体（含用户下载的 GPU 版）不覆盖；资源目录没有内置包（开发环境未运行
    打包准备脚本）时跳过。返回与离线导入一致的结果，未落盘返回 None。
    """
    module = _module(component)
    expected_tag = manifest_for(component, BUNDLED_VARIANT)["version"]
    if module.installed(data_dir):
        state = module.marker_state(data_dir)
        # 保留用户已装的 GPU/手动变体；只有旧版本内置 CPU 基础版随应用升级更新。
        if state.get("variant") != BUNDLED_VARIANT or state.get("tag") == expected_tag:
            return None
    if resources_dir is None:
        from dramaclip.infra import paths

        resources_dir = paths.resolve_resources_dir()
    source = bundled_source(resources_dir, component)
    if not (source / "manifest.json").is_file():
        return None
    return install_local(
        data_dir,
        component=component,
        variant=BUNDLED_VARIANT,
        source=source,
        variant_reason="使用安装包内置的 CPU 基础版",
    )


def _required_exes(component: str) -> tuple[str, ...]:
    if component == COMPONENT_AUDIO:
        return ("audiocpp_server.exe", "audiocpp_cli.exe")
    return ("llama-server.exe",)


def install_local(
    data_dir: Path,
    *,
    component: str,
    variant: str,
    source: Path,
    on_progress: Any | None = None,
    variant_reason: str = "从本地离线包导入",
) -> dict[str, Any]:
    """从本地离线包导入运行时：先整包校验，再解压到暂存目录，成功后原子替换。"""
    expected = manifest_for(component, variant)
    _directory, archives = resolve_import_archives(source, expected)
    module = _module(component)
    dest = module.tool_dir(data_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{dest.name}.import-", dir=str(dest.parent))
    )
    backup: Path | None = None
    try:
        landed: list[str] = []
        for index, archive in enumerate(archives):
            landed.extend(module.extract_archive(archive, staging))
            if on_progress is not None:
                on_progress(
                    10.0 + (index + 1) / len(archives) * 80.0,
                    f"解压 {archive.name}",
                )
        missing = [name for name in _required_exes(component) if not (staging / name).is_file()]
        if missing:
            raise ValueError(
                f"解压后未找到 {' / '.join(missing)}，请检查离线包内容与资产登记"
            )
        marker = {
            "tag": expected["version"],
            "variant": variant,
            "files": sorted(set(landed)),
        }
        (staging / _marker_name(component)).write_text(
            json.dumps(marker, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        if dest.exists():
            backup = dest.parent / f".{dest.name}.backup-{uuid.uuid4().hex}"
            dest.rename(backup)
        staging.rename(dest)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
        if component == COMPONENT_AUDIO:
            from dramaclip.infra import gpu_fuse

            gpu_fuse.clear(data_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists() and not dest.exists():
            backup.rename(dest)
        raise
    if on_progress is not None:
        on_progress(100.0, "完成")
    return {
        "dir": str(dest),
        "variant": variant,
        "tag": expected["version"],
        "variant_reason": variant_reason,
    }
