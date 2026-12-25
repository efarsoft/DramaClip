"""设备画像：把硬件探测结果翻成「哪些能力可用」给引擎页/设置用。

旧本地语音栈（faster-whisper/FunASR/ONNX 人声分离）退役后，设备画像只负责
本地视觉推理（llama.cpp）的档位可用性：纯 Python 读取硬件 + 显卡快照，不依赖
torch/onnxruntime/ctranslate2，避免探测本身触发旧运行库加载。
"""

from __future__ import annotations

from typing import Any

# llama.cpp 视觉档位的显存门槛（GB，估算模型 + KV 上下文）；键与 ModelSpec.model_id
# 末段一致，前端 visualCapKey 直接拼成 local_visual_<suffix>。
_VISUAL_MIN_VRAM_GB = {
    "2b": 4.0,
    "4b": 6.0,
    "8b": 8.0,
    "e4b": 6.0,
    "e2b": 4.0,
}


def profile(
    gpu_snapshot: dict[str, Any] | None = None,
    visual_backend: str | None = None,
) -> dict[str, Any]:
    """生成设备画像与能力表。入参已由调用方探测完，这里纯计算不 IO。"""
    snapshot = gpu_snapshot if isinstance(gpu_snapshot, dict) else {}
    vendor = str(snapshot.get("vendor") or "").strip().lower()
    gpu_name = str(snapshot.get("name") or "").strip()
    gpu_vram_mb = _int_or(snapshot.get("memory_total_mb"))
    gpu_vram_gb = round(gpu_vram_mb / 1024, 1) if gpu_vram_mb > 0 else 0.0
    is_nvidia = vendor == "nvidia" or "nvidia" in gpu_name.lower()
    backend = str(
        visual_backend
        or snapshot.get("visual_backend")
        or ("cuda" if is_nvidia else "cpu")
    ).strip().lower()
    caps: list[str] = []
    for suffix, min_gb in _VISUAL_MIN_VRAM_GB.items():
        if backend != "cuda" or not is_nvidia or gpu_vram_gb >= min_gb:
            caps.append(f"local_visual_{suffix}")

    summary = _summary(
        gpu_name=gpu_name,
        gpu_vram_gb=gpu_vram_gb,
        is_nvidia=is_nvidia,
        backend=backend,
    )
    return {
        "gpu_name": gpu_name,
        "gpu_vram_mb": gpu_vram_mb,
        "gpu_vram_gb": gpu_vram_gb,
        "cuda": is_nvidia,
        "visual_backend": backend,
        "visual_ready": bool(caps),
        "caps": caps,
        "summary": summary,
        "cuda_runtime_installed": False,
    }


def _int_or(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _summary(
    *,
    gpu_name: str,
    gpu_vram_gb: float,
    is_nvidia: bool,
    backend: str,
) -> str:
    if not gpu_name:
        return f"未检测到独立显卡 · 本地视觉走 {backend or 'cpu'} 档"
    label = f"{gpu_name} {gpu_vram_gb}GB" if gpu_vram_gb else gpu_name
    if not is_nvidia:
        return f"{label} · 非 NVIDIA 显卡，本地视觉走 {backend} 档"
    return f"{label} · 本地视觉可用（{backend} 加速）"
