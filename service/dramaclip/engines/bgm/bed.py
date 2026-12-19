"""把 cue 表拼成一条与成片等长的床 wav（0.2.8 E1）。

三段工序，每段都能单独解释：

1. **每个 cue 先落一条自己的 wav**：有曲目的走「首拍对齐 + 循环补齐 + 响度归一」
   （首拍按 cue 各自算，不是整片一个偏移——每个 cue 都从曲头静音区起播才是「碎」
   的主因）；没有曲目的落等长静音（显式留空，不拿别的情绪顶）。
2. **相邻 cue 用 0.8s acrossfade 串起来**：每个 cue 多备 0.8s（末段除外），
   串完刚好等于成片长度，不多不少。
3. **按内容摘要缓存**：同片重跑直接复用，改一段情绪标签就换一份摘要重拼。

调色板（采样率 / 声道 / 编码）与段混音同一口径：48kHz stereo、s16 wav——床是
中间产物，不吃 AAC 那一代损失，落床的响度归一才准。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from pathlib import Path

from dramaclip.engines.bgm import cues as cue_mod
from dramaclip.engines.exporter import bgm_bed
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

#: 与段混音同口径（`film_assembly._SEGMENT_SAMPLE_RATE`）：48k stereo，避免
#: 与成片音轨协商出别的布局（协商会悄悄下混）。
_BED_SAMPLE_RATE = 48000
_BED_LAYOUT = "stereo"


def _cue_audio_args(
    cue: cue_mod.BedCue, need: float, out: Path, *, cancel: threading.Event | None
) -> None:
    """落一条 cue 的 wav：曲目循环 / 静音。

    曲目首拍用 `bgm_bed._bed_first_beat_s`（按曲目缓存）；增益用
    `bgm_bed._bed_gain_db`（曲目实测 LUFS → 床锚 −28 LUFS），量不到回退固定 0.15。
    `-stream_loop -1` 先循环再 `-ss`：起播点落在首拍，且短曲能补满整段 cue。
    """
    if cue.track is None:
        runner.run(
            [
                "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi",
                "-i", f"anullsrc=r={_BED_SAMPLE_RATE}:cl={_BED_LAYOUT}",
                "-t", f"{need:.3f}",
                "-c:a", "pcm_s16le",
                str(out),
            ],
            timeout_s=300,
            cancel=cancel,
        )
        return
    offset = bgm_bed._bed_first_beat_s(cue.track)
    gain_db = bgm_bed._bed_gain_db(cue.track, cancel=cancel)
    gain = (
        f"volume={gain_db:+.2f}dB" if gain_db is not None else f"volume={bgm_bed._BGM_BED_VOLUME}"
    )
    runner.run(
        [
            "-hide_banner", "-loglevel", "error", "-y",
            "-stream_loop", "-1",
            "-ss", f"{offset:.3f}",
            "-i", str(cue.track),
            "-t", f"{need:.3f}",
            "-af",
            f"aformat=sample_rates={_BED_SAMPLE_RATE}:channel_layouts={_BED_LAYOUT},{gain}",
            "-c:a", "pcm_s16le",
            str(out),
        ],
        timeout_s=300,
        cancel=cancel,
    )


def build_bed(
    bed_cues: Sequence[cue_mod.BedCue],
    spans: Sequence[float],
    out_path: Path,
    *,
    work_dir: Path,
    cancel: threading.Event | None = None,
) -> Path:
    """按 cue 表拼床，写到 `out_path`；返回该路径。"""
    if not bed_cues:
        raise ValueError("cue 表为空：不该走到拼床")
    work_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    total = 0.0
    for index, (cue, span) in enumerate(zip(bed_cues, spans, strict=True)):
        last = index == len(bed_cues) - 1
        # 除末段外每段多备一个交叉淡入淡出的长度：串完刚好等于成片长度。
        need = span if last else span + cue_mod.CUE_XFADE_S
        part = work_dir / f"cue_{index:02d}.wav"
        _cue_audio_args(cue, need, part, cancel=cancel)
        parts.append(part)
        total += need
    if len(parts) == 1:
        parts[0].replace(out_path)
        return out_path
    filter_complex = ""
    previous = "[0:a]"
    for index in range(1, len(parts)):
        out_label = "[bed]" if index == len(parts) - 1 else f"[x{index}]"
        filter_complex += (
            f"{previous}[{index}:a]acrossfade=d={cue_mod.CUE_XFADE_S}:c1=qsin:c2=qsin{out_label};"
        )
        previous = out_label
    runner.run(
        [
            "-hide_banner", "-loglevel", "error", "-y",
            *(arg for part in parts for arg in ("-i", str(part))),
            "-filter_complex", filter_complex.rstrip(";"),
            "-map", "[bed]",
            "-t", f"{total - cue_mod.CUE_XFADE_S * (len(parts) - 1):.3f}",
            "-c:a", "pcm_s16le",
            str(out_path),
        ],
        timeout_s=600,
        cancel=cancel,
    )
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError("BGM 床未产出文件")
    return out_path


def build_bed_cached(
    bed_cues: Sequence[cue_mod.BedCue],
    spans: Sequence[float],
    cache_dir: Path,
    work_dir: Path,
    *,
    cancel: threading.Event | None = None,
) -> Path:
    """按内容摘要缓存拼床：命中直接返回，未命中拼完落缓存。

    缓存的是**中间产物**（wav 床），不是成片：同片重跑省下拼床与逐段首拍测量的
    时间，成片仍走完整的混音与响度归一。
    """
    key = cue_mod.fingerprint(bed_cues, spans)
    cached = cache_dir / f"{key}.wav"
    if cached.is_file() and cached.stat().st_size > 0:
        _LOGGER.info("BGM 床复用缓存：%s（%d 个 cue）", cached.name, len(bed_cues))
        return cached
    cache_dir.mkdir(parents=True, exist_ok=True)
    built = build_bed(bed_cues, spans, work_dir / "bed.wav", work_dir=work_dir, cancel=cancel)
    built.replace(cached)
    _LOGGER.info("BGM 床已拼：%s（%d 个 cue，%.1fs）", cached.name, len(bed_cues), sum(spans))
    return cached
