"""llama.cpp 视觉轨二进制的资产登记与下载。

落位于 ``data/tools/llama.cpp/``。按显卡挑变体：N 卡按驱动 CUDA 上限与算力在
CUDA 13.5 / 12.4 两档里选，AMD / Intel 等显卡用 Vulkan 档，无可用显卡用 CPU 档。
资产按 tag 锁定字节数与 SHA256；下载走 GitHub 直连与 gh-proxy 双源；解压后
扁平化到工具目录根，保证 llama-server.exe 与 DLL 同层。
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

from dramaclip.infra import gpu
from dramaclip.infra.model_manager.archive_utils import member_parts as _member_parts
from dramaclip.infra.model_manager.fetch import download_file, require_sha256

LLAMA_TAG = "b12977"
_DOWNLOAD_ROOT = "https://github.com/ggml-org/llama.cpp/releases/download"
_PROXY_PREFIX = "https://gh-proxy.com/"

SERVER_REL = Path("tools") / "llama.cpp" / "llama-server.exe"
_MARKER = "llama.cpp.asset.json"

_Asset = tuple[str, int, str]  # (归档文件名, 字节数, sha256)

_CUDA135_ZIPS: tuple[_Asset, ...] = (
    (
        "llama-b12977-bin-win-cuda-13.5-x64.zip",
        234761095,
        "9498ee96fc0f1864422d0d9cc82edb0d5e604e3dc1b4dc80560d356a5d623a6e",
    ),
    (
        "cudart-llama-bin-win-cuda-13.5-x64.zip",
        426314199,
        "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
    ),
)
_CUDA124_ZIPS: tuple[_Asset, ...] = (
    (
        "llama-b12977-bin-win-cuda-12.4-x64.zip",
        375547503,
        "0a95aeee1a1289fb88b982f40885d9a404a5d924d127c8f8b75e6242a24a9591",
    ),
    (
        "cudart-llama-bin-win-cuda-12.4-x64.zip",
        391443627,
        "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
    ),
)
_VULKAN_ZIPS: tuple[_Asset, ...] = (
    (
        "llama-b12977-bin-win-vulkan-x64.zip",
        38599391,
        "7eb25d19b6279242eadcd6bca45a1ffb2660b7de7fe074014ae6e2dc739c511f",
    ),
)
_CPU_ZIPS: tuple[_Asset, ...] = (
    (
        "llama-b12977-bin-win-cpu-x64.zip",
        25598865,
        "1c61e1b217253870cd32b1f8b066c8d9873776b30a3f26720f33468361dd78f8",
    ),
)

_VARIANTS: dict[str, tuple[_Asset, ...]] = {
    "cuda135": _CUDA135_ZIPS,
    "cuda124": _CUDA124_ZIPS,
    "vulkan": _VULKAN_ZIPS,
    "cpu": _CPU_ZIPS,
}

# CUDA 12.x 依赖 minor version compatibility：≥ 12.0 的驱动即可跑 12.4 构建。
_CUDA12_MIN = 12.0
# CUDA 13.x 需要 ≥ 580 驱动（nvidia-smi 报 13.0 起）；13.5 构建只在 13 档内选。
_CUDA13_MIN = 13.0
# CUDA 13 删掉了 Maxwell / Pascal / Volta 内核，Turing（7.5）是 13.x 的最低架构。
_TURING_CC = 7.5
# Blackwell（数据中心 10.0 / 消费级 12.0）要 CUDA 12.8+ 编译的 sm_100 / sm_120 内核：
# 12.4 构建点不亮，只能用 13.5 档或 Vulkan。
_BLACKWELL_CC = 10.0
# CUDA 12.x 支持的最低架构（Maxwell 5.0）；更低（Kepler）只能走 Vulkan。
_MAXWELL_CC = 5.0


def tool_dir(data_dir: Path) -> Path:
    return data_dir / "tools" / "llama.cpp"


def server_exe(data_dir: Path) -> Path:
    return tool_dir(data_dir) / "llama-server.exe"


def installed(data_dir: Path) -> bool:
    return server_exe(data_dir).is_file()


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
    """按显卡与驱动挑变体：cuda135 / cuda124 / vulkan / cpu。

    N 卡三档：Turing 及更新且驱动支持 CUDA 13 → cuda135；算力 5.0–9.x 且驱动
    支持 CUDA 12 → cuda124；Blackwell 配旧驱动、Maxwell 之前、驱动读不出 → vulkan
    兜底（Vulkan 只要驱动带 VK 就能跑，且 A/I 卡走同一条线）。非 N 卡有显卡就
    vulkan，无显卡才 cpu。
    """
    vendors = _vendors(adapters)
    if "nvidia" in vendors:
        cap = _cc(compute_cap)
        if cap >= _BLACKWELL_CC:
            return "cuda135" if _at_least(max_cuda_version, _CUDA13_MIN) else "vulkan"
        if cap >= _TURING_CC:
            if _at_least(max_cuda_version, _CUDA13_MIN):
                return "cuda135"
            return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
        if cap >= _MAXWELL_CC:
            return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
        if cap > 0:
            return "vulkan"
        # 算力读不出（老驱动/无 nvidia-smi）：12.4 档覆盖面最宽，13.x 只到 Turing
        return "cuda124" if _at_least(max_cuda_version, _CUDA12_MIN) else "vulkan"
    if vendors & {"amd", "intel", "other"}:
        return "vulkan"
    return "cpu"


def variant_reason(
    variant: str, max_cuda_version: str = "", compute_cap: str = "", vendor: str = ""
) -> str:
    """变体选择或降级原因（给人看的一整句）。"""
    if variant == "cuda135":
        return (
            f"N 卡算力 {compute_cap or '?'}、驱动 CUDA {max_cuda_version} ≥ 13："
            "装 CUDA 13.5 档"
        )
    if variant == "cuda124":
        return f"N 卡驱动 CUDA {max_cuda_version or '?'}：装 CUDA 12.4 档（算力 5.0 起的通用档）"
    if variant == "vulkan":
        if vendor == "nvidia":
            if _cc(compute_cap) >= _BLACKWELL_CC:
                return (
                    f"新架构（算力 {compute_cap}）要 CUDA 13 档，驱动只到 CUDA "
                    f"{max_cuda_version or '?'}：装 Vulkan 档"
                )
            if 0 < _cc(compute_cap) < _MAXWELL_CC:
                return (
                    f"N 卡算力 {compute_cap} 低于 CUDA 12.4 档下限 5.0"
                    "（构建无该架构内核）：装 Vulkan 档"
                )
            return f"N 卡驱动 CUDA {max_cuda_version or '读不出'} 跑不了 CUDA 档：装 Vulkan 档兜底"
        if not vendor:
            return "指定 Vulkan 档（未做显卡探测）"
        label = gpu.VENDOR_LABELS.get(vendor, "非 N 卡")
        if vendor == "intel":
            return (
                "Intel 显卡（Arc 独显 / 核显）：装 Vulkan 档"
                "（跨厂商 GPU 后端，约 37MB；Arc 建议开启 ReBAR）"
            )
        return f"{label} 显卡：装 Vulkan 档（跨厂商 GPU 后端，约 37MB）"
    return "未检测到可用显卡：装 CPU 档"


def _sources_for(name: str) -> list[str]:
    tail = f"/{name}"
    base = f"{_DOWNLOAD_ROOT}/{LLAMA_TAG}{tail}"
    return [f"{_PROXY_PREFIX}{base}", base]


def _extract_zip_flat(archive: Path, dest: Path) -> list[str]:
    """将压缩包内文件扁平解压到 dest 根目录。"""
    landed: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            _member_parts(member.filename)
            if member.is_dir():
                continue
            rel = (
                member.filename.split("/", 1)[1]
                if "/" in member.filename
                else member.filename
            )
            target = dest.joinpath(_member_parts(rel)[-1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member))
            if target.name not in landed:
                landed.append(target.name)
    return landed


def extract_archive(archive: Path, dest: Path) -> list[str]:
    """扁平解压一个已校验归档（离线导入复用）。"""
    return _extract_zip_flat(archive, dest)


def install(
    data_dir: Path,
    *,
    cancel: threading.Event,
    on_progress: Any | None = None,
    variant: str | None = None,
) -> dict[str, Any]:
    """下载并安装所选 llama.cpp 变体。

    先把全部归档下完校验，再统一解压：中途失败不会留下「只有 exe、没有运行库」
    的半装状态（那时 installed() 会误报已就绪，重试还被拒）。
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
                    _member_parts(member.filename)
            landed.extend(_extract_zip_flat(archive, staging))
            archive.unlink(missing_ok=True)
            if on_progress is not None:
                on_progress(
                    min(99.0, 80 + (index + 1) / len(archives) * 19),
                    f"解压 {archive.name}",
                )

        if not (staging / "llama-server.exe").is_file():
            raise RuntimeError("解压后未找到 llama-server.exe，请更新资产登记")

        marker = {"tag": LLAMA_TAG, "variant": variant, "files": sorted(set(landed))}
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
        "tag": LLAMA_TAG,
        "variant_reason": reason,
    }
