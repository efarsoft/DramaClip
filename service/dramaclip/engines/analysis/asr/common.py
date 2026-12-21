"""ASR 引擎公共层：Protocol、日志器与繁简归一。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.infra import compute

_LOGGER = logging.getLogger(__name__)


def simplify(text: str) -> str:
    """繁→简归一（opencc 懒加载；未安装时原样返回）。"""
    try:
        from opencc import OpenCC
    except ImportError:
        return text
    return str(OpenCC("t2s").convert(text))


class AsrEngine(Protocol):
    """ASR 引擎接口：输入 16k 单声道 wav，输出带时间戳的转写段。"""

    @property
    def name(self) -> str: ...

    @property
    def supports_diarization(self) -> bool:
        """能否给转写段打说话人标签——`asr.diarization` 的认领方，做不到必须如实说。"""
        ...

    @property
    def supports_hotwords(self) -> bool:
        """能否吃热词——吃不下必须如实说，调用方据此不传并在任务里说清楚。"""
        ...

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]: ...

    def compute(self) -> compute.ComputeReport | None:
        """最近一次真实转写的算力回执；没跑过返回 None，不猜。"""
        ...

    def close(self) -> None:
        """退役引擎并释放资源；必须幂等。"""
        ...
