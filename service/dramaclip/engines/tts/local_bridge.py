"""本地配音落盘收口：生成与交付格式解耦。

生成侧一律先产 WAV；`finalize_audio` 按目标扩展名统一收口（同容器直接搬，
`.mp3` 目标按固定码率编码），保证短句、长文本分块与不同引擎的产物是同一个
编码参数。
"""

from __future__ import annotations

import os
import subprocess  # noqa: S404 - 固定调用 ffmpeg
import uuid
from pathlib import Path

#: 落盘 mp3 的码率。2026-12-10 实测（同一段 22.05k 单声道 PCM 逐档编码后与源码
#: 求 SNR）：32k=12.6dB、64k=20.5dB、96k=23.8dB、128k=24.4dB——96k 已是这条
#: 22.05kHz 素材的收益拐点。
_MP3_BITRATE_KBPS = 96
#: 对外只读别名：电平契约/停顿拼接那两处也要钉同一个码率（同一件事不留第二个数）。
MP3_BITRATE_KBPS = _MP3_BITRATE_KBPS


def finalize_audio(wav_path: Path, out_path: Path) -> None:
    """把合成出的 WAV 统一收口到目标文件：同容器直接搬，`.mp3` 目标按固定码率编码。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix != ".mp3":
        os.replace(wav_path, out_path)
        return
    tmp = out_path.with_name(f"{out_path.stem}.{uuid.uuid4().hex}.enc.mp3")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(wav_path),
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        f"{_MP3_BITRATE_KBPS}k",
        "-ac",
        "1",
        str(tmp),
    ]
    try:
        completed = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace")
        if completed.returncode != 0 or not tmp.is_file():
            detail = (completed.stderr or "").strip().splitlines()
            raise RuntimeError(
                "配音落盘编码失败（ffmpeg libmp3lame）："
                + ("; ".join(detail[-3:]) if detail else f"exit={completed.returncode}")
            )
        os.replace(tmp, out_path)
    finally:
        tmp.unlink(missing_ok=True)
    # 两个分支对源文件同一条语义：收口完成后源 WAV 不留（否则缓存目录里
    # 每段都多一份等长的无损副本，容量翻十倍，还会被“按扩展名找音频”的代码捡到）
    wav_path.unlink(missing_ok=True)
