"""成片 contact sheet（0.2.8 V 线）：导完抽 16 帧拼 4×4 一张图，落 `data/contact_sheets/`。

为什么放在自检这一步而不是编码尾部：拼图要**成片时长**，而那正是自检已经 probe
出来的数；在编码尾部再探一次时长等于同一部片探两遍，还可能探到 mux 零头不同的值。

为什么「文件在就跳过」：自检可重测（补测此片），拼图每测一次重抽 16 帧纯属白跑；
成片文件不变，拼图也不会变。
"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.analysis import contact_sheet
from dramaclip.infra.ffmpeg import runner as ffmpeg_runner

SUBDIR = "contact_sheets"


def sheet_path(data_dir: Path, export_id: str) -> Path:
    return Path(data_dir) / SUBDIR / f"{export_id}.png"


def ensure_sheet(
    data_dir: Path, export_id: str, video: Path, *, duration_s: float | None
) -> Path | None:
    """确保这张成片有拼图；生成不了返回 None（拼图是增强，不挡成绩单落库）。"""
    out = sheet_path(data_dir, export_id)
    if out.is_file() and out.stat().st_size > 0:
        return out
    if duration_s is None or duration_s <= 0:
        return None
    try:
        return contact_sheet.build_contact_sheet(
            Path(video), out, duration_s=float(duration_s)
        )
    except (ffmpeg_runner.FfmpegError, OSError, ValueError):
        return None
