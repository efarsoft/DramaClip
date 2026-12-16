"""llama-server 的设备枚举与选卡：本地视觉轨算力解析的唯一入口。

设备清单以 ``llama-server --list-devices`` 为准——它反映「这份构建在这台机器上
真能初始化的后端」：CUDA 档只列 CUDA 设备，Vulkan 档只列 Vulkan 设备，CPU 档
为空。比「显卡在场」或「文件在场」都诚实，所以选卡只看这份清单。

同一份构建若同时列出多种后端（自编译多后端），优先 CUDA：2026-11-12 真机对测
（Quadro M4000 算力 5.2，Qwen3-VL-4B，四图一组、上下文 12288）CPU ≈215s /
Vulkan ≈100s / CUDA ≈54s 每组（冷态）。官方 Windows 包是单后端的，这条只约束
自编译场景；AMD/Intel 走 Vulkan 档是另一条已实装线路。
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dramaclip.infra.model_manager import cuda_runtime

#: 后端 → 运行时 DLL（文件判据：有没有把该后端的算子库装进工具目录）
BACKEND_DLLS: tuple[tuple[str, str], ...] = (
    ("cuda", "ggml-cuda.dll"),
    ("vulkan", "ggml-vulkan.dll"),
    ("sycl", "ggml-sycl.dll"),
    ("rocm", "ggml-rocm.dll"),
)
#: 选卡优先级：CUDA 最快，Vulkan 次之（跨厂商），其余后端只在自编译包里出现
_BACKEND_ORDER = ("cuda", "vulkan", "sycl", "rocm", "metal")
#: 设备名前缀 → 后端名（Metal 的设备行写作 MTL0）
_DEVICE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("cuda", "cuda"),
    ("vulkan", "vulkan"),
    ("sycl", "sycl"),
    ("rocm", "rocm"),
    ("mtl", "metal"),
)
SERVER_REL = Path("tools") / "llama.cpp" / "llama-server.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LIST_TIMEOUT_S = 60.0
# 权重之外的显存余量：KV（上下文 12288）+ 计算缓冲 + 视觉编码缓冲。4B 实测占用
# 5.2GB = 权重 2.95GB + 2.25GB，取整留边；估低了的代价是一次启动失败后如实回退。
_CONTEXT_HEADROOM_MB = 2560
# 设备行形如「  CUDA0: NVIDIA GeForce RTX 3060 (12288 MiB, 11744 MiB free)」，
# 前缀覆盖 CUDA / Vulkan / SYCL / ROCm / MTL 等各后端。
_DEVICE_LINE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9]*\d+):\s*(.+?)\s*\((\d+)\s*MiB,\s*(\d+)\s*MiB free\)\s*$"
)


def server_exe(data_dir: Path) -> Path:
    """视觉轨 llama-server 的落位（与 engines/vision.runtime 同一约定）。"""
    return data_dir / SERVER_REL


@dataclass(frozen=True)
class GpuDevice:
    device_id: str  # llama-server 的设备名（--device 的取值），如 CUDA0 / Vulkan0
    name: str
    total_mb: int
    free_mb: int


@dataclass(frozen=True)
class Choice:
    """选卡结论：device 为空即落 CPU，reason 说清为什么。"""

    device: GpuDevice | None
    reason: str = ""


def backend_of(device_id: str) -> str:
    """设备名 → 后端名；认不出归 other。"""
    lowered = (device_id or "").strip().lower()
    for prefix, backend in _DEVICE_PREFIXES:
        if lowered.startswith(prefix):
            return backend
    return "other"


def parse_devices(text: str) -> list[GpuDevice]:
    """解析 --list-devices 输出里的 GPU 设备行；噪声行一律跳过。"""
    devices: list[GpuDevice] = []
    for line in text.splitlines():
        match = _DEVICE_LINE.match(line)
        if match is None:
            continue
        devices.append(
            GpuDevice(
                device_id=match.group(1),
                name=match.group(2),
                total_mb=int(match.group(3)),
                free_mb=int(match.group(4)),
            )
        )
    return devices


def runtime_env(data_dir: Path | None) -> dict[str, str] | None:
    """带 CUDA 运行库目录的子进程环境；None = 原样继承。

    llama.cpp 自带的 cudart 包就落在 exe 同目录（Windows 先搜 exe 目录），这里前置
    的是共用 CUDA 运行库（ctranslate2/onnxruntime 那份）；服务启动时已注入过一次，
    调用方不是服务进程（命令行/网关）时仍要靠它找到 DLL。
    """
    if data_dir is None:
        return None
    dirs = [str(d) for d in cuda_runtime.dll_dirs(data_dir)]
    if not dirs:
        return None
    return {**os.environ, "PATH": os.pathsep.join([*dirs, os.environ.get("PATH", "")])}


def list_devices(exe: Path, env: dict[str, str] | None = None) -> list[GpuDevice]:
    """跑一次 --list-devices。起不来/超时/老构建不认该参数都按空清单处理——
    调用方据此落 CPU 并留原因，探测失败不该拖垮视觉轨。"""
    try:
        result = subprocess.run(  # noqa: S603 - 固定二进制固定参数
            [str(exe), "--list-devices"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_LIST_TIMEOUT_S, creationflags=_NO_WINDOW, check=False, env=env,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return parse_devices(f"{result.stdout}\n{result.stderr}")


def required_mb(model: Path, mmproj: Path) -> int:
    """整模型卸载的显存需求估算：两份权重文件 + 上下文余量。"""
    weights = sum(p.stat().st_size for p in (model, mmproj) if p.is_file())
    return weights // (1024 * 1024) + _CONTEXT_HEADROOM_MB


def build_backend(exe: Path) -> str:
    """llama-server 旁带的是哪种 GPU 后端（纯文件判据）；"" = CPU 构建。"""
    for backend, dll in BACKEND_DLLS:
        if (exe.parent / dll).is_file():
            return backend
    return ""


def has_gpu_build(exe: Path) -> bool:
    """llama-server 旁是否带任一 GPU 后端（能力表等高频路径用）。"""
    return build_backend(exe) != ""


def _rank(device: GpuDevice) -> tuple[int, int]:
    """选卡排序键：后端优先级升序，同后端空闲显存降序。"""
    backend = backend_of(device.device_id)
    order = _BACKEND_ORDER.index(backend) if backend in _BACKEND_ORDER else len(_BACKEND_ORDER)
    return order, -device.free_mb


def choose(devices: list[GpuDevice], need_mb: int, *, explicit: bool, build: str) -> Choice:
    """按后端优先级 + 空闲显存选卡；auto 下余量不够就不上。

    显式 gpu（``explicit``）不做余量把关：那是用户的承诺，装不下由启动失败如实报错。
    """
    if not devices:
        if build == "cuda":
            return Choice(None, "CUDA 构建未枚举到设备（驱动版本与构建不匹配，或 CUDA 运行库缺失）")
        if build == "vulkan":
            return Choice(
                None, "Vulkan 构建未枚举到设备（显卡驱动不支持 Vulkan，或远程桌面会话取不到显卡）"
            )
        if build:
            return Choice(None, f"{build} 构建未枚举到设备")
        return Choice(None, "llama.cpp 为 CPU 构建（无 GPU 后端）")
    best = min(devices, key=_rank)
    if not explicit and best.free_mb < need_mb:
        return Choice(
            None,
            f"显存余量不足：需约 {need_mb / 1024:.1f}GB，"
            f"{best.name} 空闲 {best.free_mb / 1024:.1f}GB",
        )
    return Choice(best)
