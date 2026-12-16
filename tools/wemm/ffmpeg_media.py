"""用系统 ffmpeg.exe 顶替 torchcodec 的解码后端。

Windows 上 torchcodec 需要 FFmpeg 的共享库 DLL（full-shared 构建），
本机只有静态的 ffmpeg.exe，于是 `libtorchcodec_core*.dll` 加载失败。
这里直接把 wemm_media.decode_video / decode_audio 换成 ffmpeg 命令行实现，
其余（帧采样策略、时间戳、resize）仍走模型仓库原逻辑。

用法（在 run_wemm.py 里加载完 processor 后调用）：
    import ffmpeg_media
    ffmpeg_media.patch(processor)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
FFMPEG = REPO / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")


def _probe(path: str) -> dict:
    out = subprocess.run(
        [
            str(FFPROBE), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,avg_frame_rate,nb_frames:format=duration",
            "-of", "json", path,
        ],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    stream = data["streams"][0]
    num, den = (stream.get("avg_frame_rate") or "0/1").split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    duration = float(stream.get("duration") or data["format"]["duration"])
    total = int(stream.get("nb_frames") or 0) or int(round(duration * fps))
    return {
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": fps or 25.0,
        "duration": duration,
        "total_frames": total,
    }


def _frame_count(total_frames, original_fps, fps, num_frames, min_frames, max_frames):
    """复刻 wemm_video_policy.video_frame_count，避免跨包导入。"""
    lower = -(-min_frames // 2) * 2
    upper = min(max_frames, total_frames) // 2 * 2
    desired = num_frames if num_frames is not None else total_frames / original_fps * fps
    return int(min(max(desired, lower), upper, total_frames)) // 2 * 2


def decode_video(source, *, fps=2.0, num_frames=None, min_frames=4, max_frames=128, **kwargs):
    path = str(source)
    if not Path(path).is_file():
        raise ValueError(f"video path not found: {path}")
    meta = _probe(path)
    count = _frame_count(
        meta["total_frames"], meta["fps"],
        float(fps or 2.0), num_frames, int(min_frames or 4), int(max_frames or 128),
    )
    indices = np.linspace(0, meta["total_frames"] - 1, count, dtype=int).tolist()

    selector = "+".join(f"eq(n\\,{i})" for i in indices)
    proc = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-i", path,
            "-vf", f"select='{selector}'", "-vsync", "0",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg decode failed: " + proc.stderr.decode("utf-8", "replace")[-800:])

    frame_bytes = meta["width"] * meta["height"] * 3
    buf = np.frombuffer(proc.stdout, dtype=np.uint8)
    got = buf.size // frame_bytes
    if got != count:
        raise RuntimeError(f"decoded {got} frames, expected {count}")
    frames = buf[: got * frame_bytes].reshape(got, meta["height"], meta["width"], 3)

    info = dict(
        total_num_frames=meta["total_frames"],
        fps=meta["fps"],
        frames_indices=indices,
        duration=meta["total_frames"] / meta["fps"],
        width=meta["width"],
        height=meta["height"],
        video_backend="ffmpeg-cli",
    )
    return frames, info


def decode_audio(source):
    path = str(source)
    if not Path(path).is_file():
        raise ValueError(f"audio path not found: {path}")
    proc = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-i", path,
            "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
        ],
        capture_output=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace")
        if "does not contain any stream" in err or "Output file #0 does not contain" in err:
            raise ValueError("audio: no audio stream in input")
        raise RuntimeError("ffmpeg audio decode failed: " + err[-800:])
    samples = np.frombuffer(proc.stdout, dtype=np.float32).astype(np.float32, copy=True)
    if samples.size == 0 or not np.isfinite(samples).all():
        raise ValueError("Audio must contain finite, nonempty samples")
    return samples


def patch(processor=None) -> None:
    """把当前已加载的 trust_remote_code 包里的解码函数换成 ffmpeg 版本。"""
    pkg = None
    if processor is not None:
        pkg = getattr(sys.modules.get(type(processor).__module__), "__package__", None)
    if not pkg:
        pkg = next((m.rsplit(".", 1)[0] for m in sys.modules
                    if m.endswith(".processing_wemm")), None)
    if not pkg:
        raise RuntimeError("WeMM 模块尚未加载，先 from_pretrained 再 patch")

    media = sys.modules.get(f"{pkg}.wemm_media")
    proc_mod = sys.modules.get(f"{pkg}.processing_wemm")
    if media is None or proc_mod is None:
        raise RuntimeError(f"找不到 {pkg}.wemm_media / processing_wemm")

    # 让 wemm_media 内部自己调用时也走 ffmpeg 版本，同时改写 processing_wemm 的模块级引用。
    media.decode_video = decode_video
    media.decode_audio = decode_audio
    proc_mod.decode_video = decode_video
    proc_mod.decode_audio = decode_audio
    print(f"[ffmpeg] patched {pkg}.wemm_media.decode_video / decode_audio", flush=True)