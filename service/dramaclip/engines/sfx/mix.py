"""转场音效混音（0.2.8 E2）：把事件表铺到已成片的音频上，画轨零重编。

**位置很关键**：这一步排在 BGM 床（含人声躲床 sidechain）**之后**、响度归一
之前。排后面有两个直接后果，都是设计要求：

- 音效**不触发躲床**：sidechain 的触发信号在混床那一步就已经取完，音效后进来
  压不到床——「金句那声叮不能把人声床按下去」是验收项，靠顺序保证，不靠参数。
- 音效**会被整片响度归一一起算进去**：素材生成时就落到 −26 LUFS（比床锚
  −28 高 2 LU），归一那一步只会整体抬一点，不会吃掉它的存在感。

每条事件一个输入 + `adelay` 定入点，`amix normalize=0` 叠加（默认的每路
1/n 会把整条人声陪下去一半——与 `bgm_bed` 同一条纪律）。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from pathlib import Path

from dramaclip.engines.sfx import assets as sfx_assets
from dramaclip.engines.sfx.plan import SfxEvent
from dramaclip.infra.ffmpeg import probe as ffprobe_mod
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

#: 音效落床后不再做增益：素材已在生成时归一（`tools/make_sfx.py::TARGET_LUFS`）。
#: 想改响度得改素材重生成，不给运行期滑杆——「多一个旋钮」是这一版明确要避免的。
_CHANNEL_LAYOUTS = "stereo"


def _delay_ms(at_s: float) -> int:
    return max(int(round(at_s * 1000)), 0)


def _overlay_args(
    film: Path,
    events: Sequence[tuple[SfxEvent, Path]],
    out_path: Path,
    duration: float,
    *,
    lossless_intermediate: bool,
) -> list[str]:
    """拼 `-filter_complex`：每个事件一条 `adelay`，最后 `amix` 回主音轨。"""
    parts: list[str] = ["[0:a]anull[main]"]
    labels: list[str] = ["[main]"]
    for index, (event, _asset) in enumerate(events, start=1):
        delay = _delay_ms(event.at_s)
        parts.append(
            f"[{index}:a]aformat=channel_layouts={_CHANNEL_LAYOUTS},"
            f"adelay={delay}|{delay}[sfx{index}]"
        )
        labels.append(f"[sfx{index}]")
    graph = ";".join(parts) + ";" + "".join(labels) + (
        f"amix=inputs={len(labels)}:duration=first:normalize=0[a]"
    )
    inputs: list[str] = []
    for _event, asset in events:
        inputs += ["-i", str(asset)]
    audio_args = (
        ["-c:a", "pcm_s16le"] if lossless_intermediate else ["-c:a", "aac", "-b:a", "192k"]
    )
    return [
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(film),
        *inputs,
        "-filter_complex", graph,
        "-map", "0:v", "-map", "[a]",
        "-c:v", "copy",
        *audio_args,
        "-t", f"{duration:.3f}",
        str(out_path),
    ]


def resolve_events(
    events: Sequence[SfxEvent], base: Path | None = None
) -> list[tuple[SfxEvent, Path]]:
    """过滤掉缺素材的事件（同一条素材只报一次缺），保持时间顺序。"""
    resolved: list[tuple[SfxEvent, Path]] = []
    reported: set[str] = set()
    for event in events:
        asset = sfx_assets.asset_path(event.kind, base)
        if asset is None:
            if event.kind not in reported:
                reported.add(event.kind)
                _LOGGER.warning("转场音效素材缺失（%s 类）：这一类事件本条不响", event.kind)
            continue
        resolved.append((event, asset))
    return resolved


def overlay(
    film: Path,
    events: Sequence[SfxEvent],
    work_dir: Path,
    *,
    assets_base: Path | None = None,
    lossless_intermediate: bool = False,
    cancel: threading.Event | None = None,
) -> Path:
    """把事件铺到成片上，返回新文件路径（调用方决定替换或续加工）。

    没有可用事件就抛：调用方按「增强项失败」处理（留痕、成片照出），
    绝不返回原文件冒充「混过了」。
    """
    resolved = resolve_events(events, assets_base)
    if not resolved:
        raise RuntimeError("无可用转场音效素材或事件：本条不加音效")
    work_dir.mkdir(parents=True, exist_ok=True)
    duration = ffprobe_mod.probe(film).duration_s
    suffix = ".mov" if lossless_intermediate else film.suffix
    out_path = work_dir / f"sfx-mixed{suffix}"
    runner.run(
        _overlay_args(
            film, resolved, out_path, duration, lossless_intermediate=lossless_intermediate
        ),
        timeout_s=900,
        cancel=cancel,
    )
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError("转场音效混音未产出文件")
    _LOGGER.info(
        "转场音效已铺 %d 处：%s",
        len(resolved),
        "、".join(f"{event.kind}@{event.at_s:.2f}s" for event, _asset in resolved),
    )
    return out_path
