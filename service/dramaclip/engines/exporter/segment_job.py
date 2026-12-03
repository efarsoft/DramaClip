"""段级导出任务模型：编码输入、复用标记与签名上下文。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class EpisodeSourceMissing(Exception):
    """时间轴引用的源集文件缺失。"""


@dataclass
class SegmentJob:
    """一段的编码任务 + 写 sidecar 签名所需的全部上下文。

    reuse=True 的段不进线程池：产物与 sig 都已在盘上且输入签名一致。
    """

    index: int
    args: list[str]
    seg_path: Path
    inputs: dict[str, object]
    safe_start: float
    safe_end: float
    progress_duration: float
    burner_duration: float
    subtitle_source: str
    ass_sha256: str | None
    reuse: bool
