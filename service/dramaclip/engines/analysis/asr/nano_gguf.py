"""Fun-ASR-Nano（llama.cpp / GGUF 运行时）：只出文本，不出说话人。

定位（2026-12-07 实测裁定）：**精修二通道**，不是独立转写档。原因是时间轴
——它的 ``--srt`` 按 VAD 段切（一段最长 30 秒，真机 179.9 秒音频只切 25 段），
给不了产品要求的句级轴；``--vad-maxseg`` 是等长硬切（8 秒一刀），会把句子
从中间劈开。所以这里产出的 start/end 只当容器，真正的句级时间轴仍由
paraformer 提供，文本经 ``engines/analysis/refine.py`` 对齐替换。

选它的理由只有一个：重 BGM 下的文本稳定性。同一段音频叠 40% 背景音乐，
自退化 CER 3.5%（SenseVoice 11.8%）、70% 音乐下 7.5%（14.8%）。
代价是 RTF 0.19（SenseVoice 0.05），所以默认链路不跑它。
"""

from __future__ import annotations

import re
import subprocess  # noqa: S404 - 固定二进制受控参数
from pathlib import Path

from dramaclip.engines.analysis.asr.common import _LOGGER
from dramaclip.engines.analysis.models import AsrSegment

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# SRT 时间轴：00:00:00,780 --> 00:00:30,780（组 1-4 起、5-8 止）
_CLOCK = r"(\d\d):(\d\d):(\d\d)[,.](\d{1,3})"
_CUE = re.compile(rf"^{_CLOCK}\s*-->\s*{_CLOCK}\s*$")


def _seconds(hh: str, mm: str, ss: str, mmm: str) -> float:
    return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(mmm.ljust(3, "0")[:3]) / 1000


def parse_srt(text: str) -> list[AsrSegment]:
    """SRT → 段列表。空文本/坏条目跳过，不抛（运行时日志混在 stdout 里）。"""
    segments: list[AsrSegment] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = _CUE.match(lines[index].strip())
        if not match:
            index += 1
            continue
        start = _seconds(*match.group(1, 2, 3, 4))
        end = _seconds(*match.group(5, 6, 7, 8))
        body: list[str] = []
        index += 1
        while index < len(lines) and lines[index].strip():
            body.append(lines[index].strip())
            index += 1
        content = " ".join(part for part in body if part).strip()
        if content:
            segments.append(AsrSegment(start=start, end=end, text=content))
    return segments


class NanoGgufEngine:
    """Fun-ASR-Nano 的 llama.cpp 后端（nano 档，无说话人通道）。"""

    supports_diarization = False  # 声纹嵌入在另一个模型里，这条链不带

    def __init__(
        self,
        runtime_dir: Path,
        model_dir: Path,
        *,
        timeout_per_second: float = 2.0,
        timeout_floor: float = 180.0,
    ) -> None:
        self._runtime_dir = runtime_dir
        self._model_dir = model_dir
        self._timeout_per_second = timeout_per_second
        self._timeout_floor = timeout_floor

    @property
    def name(self) -> str:
        return "fun_asr_nano_gguf"

    def _exe(self) -> Path:
        # release 包解压后 exe 可能在根、avx2/ 或 cpu/ 子目录（三种形态都见过）。
        # avx2 优先：同集实测 7.2s，cpu 变体 58.4s，慢 8 倍。
        for candidate in (
            self._runtime_dir / "llama-funasr-cli.exe",
            self._runtime_dir / "avx2" / "llama-funasr-cli.exe",
            self._runtime_dir / "cpu" / "llama-funasr-cli.exe",
        ):
            if candidate.is_file():
                return candidate
        raise RuntimeError(
            f"Fun-ASR-Nano 运行时缺失：{self._runtime_dir} 下没有 llama-funasr-cli.exe"
        )

    def _file(self, name: str) -> Path:
        path = self._model_dir / name
        if not path.is_file():
            raise RuntimeError(f"Fun-ASR-Nano 权重缺失：{path}")
        return path

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if hotwords.strip():
            raise ValueError("Fun-ASR-Nano 精修通道不接热词：热词只在主转写通道生效")
        command = [
            str(self._exe()),
            "--enc", str(self._file("funasr-encoder-f16.gguf")),
            "-m", str(self._file("qwen3-0.6b-q4km.gguf")),
            "-a", str(wav_path),
            "--vad", str(self._file("fsmn-vad.gguf")),
            "--srt",
        ]
        # 超时按音频时长给（真机 179.9s 音频约 34s，留 5 倍余量）。
        duration = wav_path.stat().st_size / 32000
        timeout = max(self._timeout_floor, duration * self._timeout_per_second)
        result = subprocess.run(  # noqa: S603 - 固定二进制受控参数
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(self._runtime_dir),
            creationflags=_NO_WINDOW,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[-400:]
            raise RuntimeError(f"Fun-ASR-Nano 转写失败（exit {result.returncode}）：{detail}")
        segments = parse_srt(result.stdout or "")
        if not segments:
            raise RuntimeError("Fun-ASR-Nano 未产出任何时间轴条目（运行时输出里没有 SRT）")
        _LOGGER.info("Fun-ASR-Nano 精修通道：%d 段", len(segments))
        return segments
