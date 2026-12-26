"""转写前的人声分离（0.2.8 S 线）。

短剧几乎全程压 BGM，ASR 在有音乐的地方容易「听出」不存在的字。这里不换更大的
模型，而是把已经在用的 UVR MDX-Net（原本只服务配音参考音清洗）接到转写前面：
先剥出人声轨，再喂给同一个转写引擎。

三条纪律：
1. **失败一律回退原音轨**，不许抛错、不许阻断分析——分离是增强项，不是门禁。
2. **回退必须留痕**：调用方拿到 note，写进 warnings，用户能在回执里看见。
3. **时长必须对得上**：干声与原始音轨时长差超过 `MAX_SHIFT_S` 就判不可用，
   否则字幕时间轴会整体偏移，比「没分离」更糟。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

_LOGGER = logging.getLogger(__name__)

#: 干声与原始音轨允许的时长差（秒）。超过即判不可用——时间轴偏移会顺着字幕
#: 一路传进成片，代价远大于「这一集没剥干净」。
MAX_SHIFT_S = 0.05

#: 回退原因截断长度：原因会进 warnings 再进界面，太长会撑破一行。
_REASON_MAX = 160


@dataclass(frozen=True)
class SepResult:
    """送进 ASR 的音频 + 本次发生了什么（供回执用）。"""

    path: Path
    #: 非空表示本次没有用干声（回退/未启用），内容是给人读的原因
    note: str | None = None
    #: 是否复用了上次的干声产物
    reused: bool = False
    #: 回退时的异常类名（低基数聚合维度，不含可能带路径的异常文本）；无异常为空
    error_kind: str | None = None


def asr_input(
    wav_path: Path,
    *,
    enabled: bool,
    models_dir: Path | None = None,
    device: str = "auto",
) -> SepResult:
    """按开关返回送进 ASR 的音频。

    `enabled=False` 直接原样返回（默认路径，零成本）；启用后任何异常都退化成
    「原音轨 + 一句原因」，由管线决定记不记 warning。
    """
    if not enabled:
        return SepResult(path=wav_path)

    cleaned = _cleaned_path(wav_path)
    if _reusable(cleaned, wav_path):
        return SepResult(path=cleaned, reused=True)

    try:
        from dramaclip.engines.tts import vocal_separation
        from dramaclip.infra.paths import resolve_data_dir

        root = models_dir if models_dir is not None else resolve_data_dir() / "models"
        result = vocal_separation.clean_reference(root, wav_path, device=device)
    except Exception as exc:  # noqa: BLE001 - 增强项失败不许挡住转写
        reason = _short(f"{type(exc).__name__}: {exc}")
        _LOGGER.warning("人声分离回退原音轨：%s", reason)
        return SepResult(
            path=wav_path, note=reason, error_kind=type(exc).__name__
        )
    return SepResult(path=result.path)


def _cleaned_path(path: Path) -> Path:
    """与 `reference_clean.cleaned_path` 同一命名：<stem>.cleaned.wav。"""
    return path.with_name(path.stem + ".cleaned.wav")


def _reusable(cleaned: Path, source: Path) -> bool:
    """干声比源新才算可复用：换集/重抽音频时 mtime 变，自然失效。"""
    try:
        return cleaned.is_file() and cleaned.stat().st_mtime >= source.stat().st_mtime
    except OSError:
        return False


def _short(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else "未知原因"
    return line[:_REASON_MAX]
