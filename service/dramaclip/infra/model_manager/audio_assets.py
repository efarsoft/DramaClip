"""audio.cpp 语音运行时二进制的资产登记与下载。

落位于 data/tools/audio.cpp/。按显卡挑变体：N 卡按驱动 CUDA 上限与算力在
CUDA 13.3 / 12.4 两档里选，AMD / Intel 等显卡用 Vulkan 档，无可用显卡用 CPU 档。
资产按 tag 锁定字节数与 SHA256；下载走 GitHub 直连与 gh-proxy 双源；解压保留
model_specs/ 等目录结构，去掉压缩包自带的唯一顶层目录。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

from dramaclip.infra import gpu, gpu_fuse
from dramaclip.infra.model_manager.archive_utils import member_parts as _member_parts
from dramaclip.infra.model_manager.fetch import download_file, require_sha256
from dramaclip.infra.paths import resolve_resources_dir

AUDIOCPP_TAG = "v0.9.8-mr3-acemusic"
_DOWNLOAD_ROOT = "https://github.com/0xShug0/audio.cpp/releases/download"
_PROXY_PREFIX = "https://gh-proxy.com/"

SERVER_REL = Path("tools") / "audio.cpp" / "audiocpp_server.exe"
CLI_REL = Path("tools") / "audio.cpp" / "audiocpp_cli.exe"
# audio.cpp 预编译包不带 Silero VAD；SenseVoice 等按 VAD 分块的家族会直接报缺文件。
# 目标路径与 sha256 取自随运行时分发的 tools/gguf/silero_vad_weights_prepare.py。
VAD_REL = Path("assets/framework/models/silero_vad/silero_vad_16k.safetensors")
VAD_SIZE = 1_239_740
VAD_SHA256 = "D7FB67A5B4DE0414A0178270EE81439B9E3067C883C304AA758C247D50FFD79D"
_MARKER = "audio.cpp.asset.json"

_Asset = tuple[str, int, str]  # (归档文件名, 字节数, sha256)

_CUDA133_ZIPS: tuple[_Asset, ...] = (
    (
        "audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda13.3.zip",
        287408835,
        "4483603b89947f53c26b85a94a23dd4281ded7e20a105741b98bdef5760920e9",
    ),
    (
        "audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda13.3.zip",
        575457454,
        "995d2dc2525d7672cb3b763efa6448939a5a0ad9bd23b8ddf977f03a0a993472",
    ),
)
_CUDA124_ZIPS: tuple[_Asset, ...] = (
    (
        "audio-v0.9.8-mr3-acemusic-bin-windows-x64-cuda12.4.zip",
        476449968,
        "acc93c4ababc973b9cca29839314dcabdb0b67e0780e013c00aa5ca4fd9b28dc",
    ),
    (
        "audio-v0.9.8-mr3-acemusic-cudart-windows-x64-cuda12.4.zip",
        607273675,
        "09ed0da309344dfbaafd5eb4729198ffa931a5a08f3579226f26dfc99e839405",
    ),
)
_VULKAN_ZIPS: tuple[_Asset, ...] = (
    (
        "audio-v0.9.8-mr3-acemusic-bin-windows-x64-vulkan.zip",
        91243277,
        "e02606410b96defd68504b1d2783acd6599c201f7aabf7a84bca5d8617f7d6d7",
    ),
)
_CPU_ZIPS: tuple[_Asset, ...] = (
    (
        "audio-v0.9.8-mr3-acemusic-bin-windows-x64-cpu.zip",
        39354116,
        "870a47a2aab40366185d53fa5b1863f956902b80aa8b25c3de1006a75fdd8888",
    ),
)

_VARIANTS: dict[str, tuple[_Asset, ...]] = {
    "cuda133": _CUDA133_ZIPS,
    "cuda124": _CUDA124_ZIPS,
    "vulkan": _VULKAN_ZIPS,
    "cpu": _CPU_ZIPS,
}

_CUDA12_MIN = 12.0
_CUDA13_MIN = 13.0
_TURING_CC = 7.5
_BLACKWELL_CC = 10.0
#: audio.cpp 的 CUDA 12.4 构建只含 sm_61 起的内核（实测 DLL 无 sm_50/52），Maxwell 5.x 与
#: Pascal 6.0（P100）跑不了——低于 6.1 一律走 Vulkan；llama.cpp 不同（其构建含 sm_50）。
_PASCAL_CC = 6.1


def tool_dir(data_dir: Path) -> Path:
    return data_dir / "tools" / "audio.cpp"


def server_exe(data_dir: Path) -> Path:
    return tool_dir(data_dir) / "audiocpp_server.exe"


def cli_exe(data_dir: Path) -> Path:
    return tool_dir(data_dir) / "audiocpp_cli.exe"


def installed(data_dir: Path) -> bool:
    return server_exe(data_dir).is_file() and cli_exe(data_dir).is_file()


def vad_path(data_dir: Path) -> Path:
    return tool_dir(data_dir) / VAD_REL


def vad_installed(data_dir: Path) -> bool:
    """VAD 必须按字节与 sha256 都相符才算补齐；半份或损坏的文件不当装好。"""
    path = vad_path(data_dir)
    try:
        if not path.is_file() or path.stat().st_size != VAD_SIZE:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest().upper() == VAD_SHA256
    except OSError:
        return False


def bundled_vad() -> Path:
    """随应用分发的 VAD 权重（由 audio.cpp 官方转换脚本锁定，校验值与上游一致）。"""
    return resolve_resources_dir() / "runtime-assets" / "silero_vad" / VAD_REL.name


def ensure_vad(data_dir: Path) -> Path:
    """缺失或校验不过时把随包 VAD 放进 audio.cpp 运行时目录；失败留异常给调用方记账。"""
    target = vad_path(data_dir)
    if vad_installed(data_dir):
        return target
    source = bundled_vad()
    if not source.is_file():
        raise RuntimeError("随包 VAD 资产缺失，无法补齐语音运行时")
    data = source.read_bytes()
    if len(data) != VAD_SIZE or hashlib.sha256(data).hexdigest().upper() != VAD_SHA256:
        raise RuntimeError("随包 VAD 资产校验失败，拒绝安装")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    return target


def marker_state(data_dir: Path) -> dict[str, Any]:
    """读取安装标记；缺少或损坏时返回空状态。"""
    marker = tool_dir(data_dir) / _MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tag": "", "variant": "", "files": []}
    if not isinstance(data, dict):
        return {"tag": "", "variant": "", "files": []}
    return {
        "tag": str(data.get("tag") or ""),
        "variant": str(data.get("variant") or ""),
        "files": [str(f) for f in data.get("files") or [] if isinstance(f, str)],
    }


def variants() -> tuple[str, ...]:
    """可选变体清单（顺序即下载体积从大到小，供诊断与文案取用）。"""
    return tuple(_VARIANTS)


def assets_for(variant: str) -> tuple[_Asset, ...]:
    try:
        return _VARIANTS[variant]
    except KeyError as exc:
        raise RuntimeError(f"未知变体：{variant}") from exc


def _at_least(raw: str, floor: float) -> bool:
    head = str(raw).split()[0] if str(raw).split() else ""
    try:
        return bool(head) and float(head) >= floor
    except ValueError:
        return False


def _cc(compute_cap: str) -> float:
    try:
        return float(str(compute_cap).strip())
    except ValueError:
        return 0.0


def _vendors(adapters: list[dict[str, Any]] | None) -> set[str]:
    return {
        str(adapter.get("vendor") or "")
        for adapter in adapters or []
        if isinstance(adapter, dict)
    }


def variant_for(
    adapters: list[dict[str, Any]] | None,
    max_cuda_version: str = "",
    compute_cap: str = "",
) -> str:
    """按显卡与驱动挑变体：cuda133 / cuda124 / vulkan / cpu。"""
    vendors = _vendors(adapters)
    if "nvidia" in vendors:
        cap = _cc(compute_cap)
        if cap >= _BLACKWELL_CC:
            return "cuda133" if _at_least(max_cuda_version, _CUDA13_MIN) else "vulkan"
        if cap >= _TURING_CC:
            if _at_least(max_cuda_version, _CUDA13_MIN):
                return "cuda133"
            return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
        if cap >= _PASCAL_CC:
            return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
        if cap > 0:
            return "vulkan"
        return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
    if vendors & {"amd", "intel", "other"}:
        return "vulkan"
    return "cpu"


def variant_reason(
    variant: str, max_cuda_version: str = "", compute_cap: str = "", vendor: str = ""
) -> str:
    """变体选择或降级原因（给人看的一整句）。"""
    if variant == "cuda133":
        return (
            f"N 卡算力 {compute_cap or '?'}、驱动 CUDA {max_cuda_version} ≥ 13："
            "装 CUDA 13.3 档"
        )
    if variant == "cuda124":
        return f"N 卡驱动 CUDA {max_cuda_version or '?'}：装 CUDA 12.4 档（算力 6.1 起的通用档）"
    if variant == "vulkan":
        if vendor == "nvidia":
            if _cc(compute_cap) >= _BLACKWELL_CC:
                return (
                    f"新架构（算力 {compute_cap}）要 CUDA 13 档，驱动只到 CUDA "
                    f"{max_cuda_version or '?'}：装 Vulkan 档"
                )
            if 0 < _cc(compute_cap) < _PASCAL_CC:
                return (
                    f"N 卡算力 {compute_cap} 低于 CUDA 12.4 档下限 6.1"
                    "（构建无该架构内核）：装 Vulkan 档"
                )
            return f"N 卡驱动 CUDA {max_cuda_version or '读不出'} 跑不了 CUDA 档：装 Vulkan 档兜底"
        if not vendor:
            return "指定 Vulkan 档（未做显卡探测）"
        label = gpu.VENDOR_LABELS.get(vendor, "非 N 卡")
        if vendor == "intel":
            return (
                "Intel 显卡（Arc 独显 / 核显）：装 Vulkan 档"
                "（跨厂商 GPU 后端，约 87MB；Arc 建议开启 ReBAR）"
            )
        return f"{label} 显卡：装 Vulkan 档（跨厂商 GPU 后端，约 87MB）"
    return "未检测到可用显卡：装 CPU 档"


def _sources_for(name: str) -> list[str]:
    base = f"{_DOWNLOAD_ROOT}/{AUDIOCPP_TAG}/{name}"
    return [f"{_PROXY_PREFIX}{base}", base]


def _strip_top(names: list[str]) -> str:
    """压缩包内所有文件共享唯一顶层目录时返回带斜杠的前缀，否则空串。"""
    tops = {name.split("/", 1)[0] for name in names}
    if len(tops) == 1 and all("/" in name for name in names):
        return f"{next(iter(tops))}/"
    return ""


def _extract_zip_tree(archive: Path, dest: Path) -> list[str]:
    """按原目录结构解压到 dest（去掉唯一顶层目录），返回落盘相对路径。"""
    landed: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        files = [m for m in zf.infolist() if not m.is_dir()]
        prefix = _strip_top([m.filename.replace("\\", "/") for m in files])
        for member in files:
            name = member.filename.replace("\\", "/")
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            parts = _member_parts(name)
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member))
            rel = "/".join(parts)
            if rel not in landed:
                landed.append(rel)
    return landed


def extract_archive(archive: Path, dest: Path) -> list[str]:
    """按原目录结构解压一个已校验归档（离线导入复用）。"""
    return _extract_zip_tree(archive, dest)


def install(
    data_dir: Path,
    *,
    cancel: threading.Event,
    on_progress: Any | None = None,
    variant: str | None = None,
) -> dict[str, Any]:
    """下载并安装所选 audio.cpp 变体。

    先把全部归档下完校验，再统一解压：中途失败不会留下「只有 exe、没有运行库」
    的半装状态。
    """
    if variant is None:
        snapshot = gpu.snapshot_sync()
        raw = snapshot.get("adapters") or []
        adapters = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
        max_cuda = str(snapshot.get("max_cuda_version") or "")
        compute_cap = str(snapshot.get("compute_cap") or "")
        variant = variant_for(adapters, max_cuda, compute_cap)
        vendor = str(snapshot.get("vendor") or "")
        reason = variant_reason(variant, max_cuda, compute_cap, vendor)
    else:
        reason = f"指定 {variant} 档"
    assets = assets_for(variant)
    dest = tool_dir(data_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{dest.name}.install-", dir=str(dest.parent)))
    backup: Path | None = None
    try:
        archives: list[Path] = []
        for name, size, sha in assets:
            if cancel.is_set():
                raise RuntimeError("已取消")
            expected_sha = require_sha256(sha, label=name)
            archive = staging / name
            last: Exception | None = None
            for url in _sources_for(name):
                if cancel.is_set():
                    raise RuntimeError("已取消")
                try:
                    download_file(
                        url, archive, size, expected_sha256=expected_sha, cancel=cancel
                    )
                    last = None
                    break
                except Exception as exc:  # noqa: BLE001
                    last = exc
            if last is not None:
                archive.unlink(missing_ok=True)
                for done_archive in archives:
                    done_archive.unlink(missing_ok=True)
                raise RuntimeError(f"{name} 全部源下载失败: {last}") from last
            archives.append(archive)
            if on_progress is not None:
                on_progress(min(80.0, len(archives) / len(assets) * 80), f"下载 {name}")

        landed: list[str] = []
        for index, archive in enumerate(archives):
            if cancel.is_set():
                raise RuntimeError("已取消")
            with zipfile.ZipFile(archive) as zf:
                for member in zf.infolist():
                    if not member.is_dir():
                        _member_parts(member.filename)
            landed.extend(_extract_zip_tree(archive, staging))
            archive.unlink(missing_ok=True)
            if on_progress is not None:
                on_progress(
                    min(99.0, 80 + (index + 1) / len(archives) * 19),
                    f"解压 {archive.name}",
                )

        if not (
            (staging / "audiocpp_server.exe").is_file()
            and (staging / "audiocpp_cli.exe").is_file()
        ):
            raise RuntimeError(
                "解压后未找到 audiocpp_server.exe / audiocpp_cli.exe，请更新资产登记"
            )

        marker = {"tag": AUDIOCPP_TAG, "variant": variant, "files": sorted(set(landed))}
        (staging / _MARKER).write_text(
            json.dumps(marker, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        if dest.exists():
            backup = dest.parent / f".{dest.name}.backup-{uuid.uuid4().hex}"
            dest.rename(backup)
        staging.rename(dest)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
        # 预编译包不带 VAD：随运行时同批补齐，装完就是完整语音底座。
        ensure_vad(data_dir)
        # 重装即显式重试：清掉旧变体的 GPU 熔断账（换变体时本就对不上，同变体重装靠这行）。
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
        "tag": AUDIOCPP_TAG,
        "variant_reason": reason,
    }
