"""OCR 帧级省算画像。

只基于已经识别出的帧文本做事后统计，不跳过任何推理、不改变字幕条合并结果。
空白帧与连续稳定帧占比用于判断门控/帧复用的潜在收益上限；真实的推理前空白
门控与图像复用需要额外的便宜视觉特征和强制校准，不能直接把这里的事后比例当成
可安全跳过的比例。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

FrameText = tuple[float, str, float]


@dataclass(frozen=True)
class OcrFrameProfile:
    """一轮采样帧的文本侧计数。

    stable_frames 是与上一未中断文本帧相似、本可考虑复用上帧结果的采样帧数；
    空帧会中断连续性，空帧后重新出现的第一帧不计为稳定帧。
    """

    frames: int
    empty_frames: int
    text_frames: int
    stable_frames: int
    chars: int

    @property
    def stable_ratio_all(self) -> float:
        return self.stable_frames / self.frames if self.frames else 0.0

    @property
    def stable_ratio_text(self) -> float:
        return self.stable_frames / self.text_frames if self.text_frames else 0.0


def build_frame_profile(
    frame_texts: Sequence[FrameText],
    *,
    similar: Callable[[str, str], bool],
) -> OcrFrameProfile:
    """按帧序统计空白、字词与连续相似帧；相似判定由调用方注入以对齐合并口径。"""

    empty_frames = 0
    stable_frames = 0
    chars = 0
    open_text: str | None = None

    for _timestamp, text, _conf in frame_texts:
        chars += len(text)
        if not text:
            empty_frames += 1
            open_text = None
            continue
        if open_text is not None and similar(text, open_text):
            stable_frames += 1
            if len(text) > len(open_text):
                open_text = text
        else:
            open_text = text

    frames = len(frame_texts)
    return OcrFrameProfile(
        frames=frames,
        empty_frames=empty_frames,
        text_frames=frames - empty_frames,
        stable_frames=stable_frames,
        chars=chars,
    )


@dataclass
class OcrStageTimings:
    """抽帧阶段累计秒数：ffmpeg 抽帧/裁剪/缩放/写盘的串行耗时。

    模型推理耗时由 OCR 调用方在引擎执行处自行累计，避免把帧池排队与等锁时间
    误计成模型推理。
    """

    extract_seconds: float = 0.0

    def add_extract(self, seconds: float) -> None:
        self.extract_seconds += float(seconds)
