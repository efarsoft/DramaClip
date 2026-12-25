"""推理前空白字幕带的廉价视觉信号与 shadow 对照统计。

当前阶段只计算信号并与真实 OCR 是否出字对照，输出“理论可省 / 样本内误伤”
分布，不跳过任何一次推理。阈值必须经多部剧、多机型的真实裁剪字幕带校准；
OCR 为空不等于画面一定无字（可能是漏检、道具字或淡出残迹），因此这里的
“零误伤”只表示对已观测到的 OCR 有字帧成立，不能直接当作安全门控阈值。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# high-pass 残差的最低灰度差：低于它视为压缩噪声/平坦底，而不是笔画边缘。
_MIN_DELTA = 24.0
# 稳健离散度阈值系数：残差中位数 + k*1.4826*MAD，抗少量亮笔画拉高阈值。
_MAD_K = 6.0
# 背景模糊核约为字幕带高度的比例：需明显大于笔画宽度，把文字融进背景估计。
_BLUR_RATIO = 0.25


def ink_score(gray: object) -> float | None:
    """返回高对比笔画像素占比（0~1）；输入无法评分时返回 None。

    用“灰度与大核模糊背景的绝对差”做高频残差，亮字、暗字与渐变底条都能处理：
    缓慢变化的背景被模糊近似扣除，只有笔画/描边这类局部强对比留下。
    """

    try:
        import cv2
        import numpy as np
    except ImportError:  # OCR 通道本应携带 cv2/numpy；缺失时门控信号整体降级为不可用。
        return None

    g = np.asarray(gray)
    if g.ndim != 2 or g.size == 0:
        return None

    height, width = g.shape
    edge = min(height, width)
    ksize = max(3, int(round(height * _BLUR_RATIO)))
    if ksize % 2 == 0:
        ksize += 1
    if ksize > edge:
        ksize = edge if edge % 2 == 1 else edge - 1
    if ksize < 3:
        return None

    background = cv2.GaussianBlur(g, (ksize, ksize), 0)
    residual = cv2.absdiff(g, background).astype(np.float32)
    flat = residual.ravel()
    median = float(np.median(flat))
    mad = float(np.median(np.abs(flat - median)))
    threshold = max(_MIN_DELTA, median + _MAD_K * 1.4826 * mad)
    return float(np.count_nonzero(flat >= threshold)) / float(flat.size)


def read_ink_score(image_path: str | Path) -> float | None:
    """读取裁剪后的字幕带并计算墨量；任何读取/解码失败都降级为 None。

    门控只是省算优化，绝不能因为判空信号异常而影响 OCR 主流程。
    """

    try:
        import cv2

        gray = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    except Exception:
        return None
    if gray is None:
        return None
    try:
        return ink_score(gray)
    except Exception:
        return None


def _quantile(values: Sequence[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = quantile * (len(ordered) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


@dataclass(frozen=True)
class BlankShadowReport:
    """一组采样帧的墨量分布与样本内保守阈值对照。"""

    scored: int
    ocr_empty: int
    ocr_text: int
    unscored: int
    empty_p50: float | None
    empty_p90: float | None
    empty_max: float | None
    text_min: float | None
    text_p10: float | None
    text_p50: float | None
    # 取所有 OCR 有字帧的最低墨量作为严格上界：判空用 score < threshold，
    # 因此已观测有字帧在该阈值下不会被误判为空。
    strict_threshold: float | None
    strict_skippable: int


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{100.0 * value:.2f}%"


class BlankShadowStats:
    """按 OCR 是否出字分两组累计墨量；只做 shadow 统计，不产生跳过决策。"""

    def __init__(self) -> None:
        self._empty_scores: list[float] = []
        self._text_scores: list[float] = []
        self.unscored = 0

    def add(self, score: float | None, *, has_text: bool) -> None:
        if score is None:
            self.unscored += 1
            return
        if has_text:
            self._text_scores.append(score)
        else:
            self._empty_scores.append(score)

    def report(self) -> BlankShadowReport | None:
        empty = self._empty_scores
        text = self._text_scores
        scored = len(empty) + len(text)
        if scored == 0:
            return None

        strict_threshold = min(text) if text else None
        strict_skippable = 0
        if strict_threshold is not None:
            strict_skippable = sum(score < strict_threshold for score in empty)

        return BlankShadowReport(
            scored=scored,
            ocr_empty=len(empty),
            ocr_text=len(text),
            unscored=self.unscored,
            empty_p50=_quantile(empty, 0.50),
            empty_p90=_quantile(empty, 0.90),
            empty_max=max(empty) if empty else None,
            text_min=min(text) if text else None,
            text_p10=_quantile(text, 0.10),
            text_p50=_quantile(text, 0.50),
            strict_threshold=strict_threshold,
            strict_skippable=strict_skippable,
        )

    def format_log(self) -> str:
        report = self.report()
        if report is None:
            return ""
        threshold = (
            "—"
            if report.strict_threshold is None
            else f"{100.0 * report.strict_threshold:.2f}%"
        )
        return (
            "OCR 空白门控 shadow：有效 "
            f"{report.scored} 帧（OCR 空 {report.ocr_empty} / 有字 {report.ocr_text}"
            f"，评分失败 {report.unscored}）；空帧墨量 p50/p90/max="
            f"{_pct(report.empty_p50)}/{_pct(report.empty_p90)}/{_pct(report.empty_max)}"
            "；有字 min/p10/p50="
            f"{_pct(report.text_min)}/{_pct(report.text_p10)}/{_pct(report.text_p50)}"
            f"；样本内零误伤阈值 {threshold} 以下可省 "
            f"{report.strict_skippable}/{report.ocr_empty} 个 OCR 空帧"
            "（仅统计，未跳过推理）"
        )
