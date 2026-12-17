"""参考音频清洗「彻底档」：统一走 audio.cpp 的 HTDemucs 人声分离。

这里只保留调用方稳定的返回类型；旧 UVR/tts-venv 分离链路与失败回退已退役，
audio.cpp 不可用时直接抛错（失败原因由 RPC 层原样带出，不静默换档）。
「快速档」（ffmpeg 滤镜链，零依赖）仍在 reference_clean.py。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dramaclip.infra.compute import ComputeReport


@dataclass(frozen=True)
class SeparationResult:
    """分离产物 + 本次实际算力回执（GPU 是否真的生效以它为准）。"""

    path: Path
    compute: ComputeReport


def clean_reference(
    models_dir: Path,
    src: Path,
    *,
    device: str = "auto",
    cuda_dll_dir: Path | None = None,
) -> SeparationResult:
    """分离出干声并落 <stem>.cleaned.wav；仅走 audio.cpp，不再回退旧链路。"""
    _ = cuda_dll_dir  # 保留旧调用签名；audio.cpp 自己管理 CUDA 运行库
    from dramaclip.engines.tts import audiocpp_separation

    separated = audiocpp_separation.clean_reference(models_dir, src, device=device)
    return SeparationResult(path=separated.path, compute=separated.compute)
