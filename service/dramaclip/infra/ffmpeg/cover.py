"""项目封面：从视频截一帧生成缩略图（封面属增强项，失败不阻塞主流程）。

A1 源截帧：成品封面必须从**源素材**截（api/export 侧传入源文件 + `composition_vf`），
因为成片帧上烧着解说字幕，再叠 drawtext 大标题就是两行字打架、砸信息流点击率。
`composition_vf` 只复现成片的**构图三级链**（increase 填充 → 跟脸裁窗 → 输出分辨率，
见 encoder.cut_segment_args）；eq/fade/setpts/ass 一律不接——eq 不改构图、fade 会让
封面发灰、ass 正是本次要去掉的字幕、setpts 属变速不改单帧几何。

可选标题字层：给了 `title` 时在截帧上烧标题（drawtext）。转义方案选 `textfile=`——
标题内容写临时 UTF-8 文件，drawtext 的 `:` `'` `\\` 文本转义坑全部绕开；滤镜串里
只剩两处路径值，用与 `caption_font.fontsdir_option` 同款（真机验证过）的
「单引号包住 + 盘符冒号 `\\:`」转义。字层任何一步失败都降级无字层截帧，永不 raise。
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import tempfile
from pathlib import Path

from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

# 封面出图宽度：1080（信息流实际展示 720-1080 级，480 会糊）；字号按宽反推，
# 不按高（9:16 下 h/12 会横向爆宽）。缩略与字层共用这一个常量。
_COVER_WIDTH = 1080
_COVER_THUMB_VF = f"scale={_COVER_WIDTH}:-2"
# 字号边界随宽度等比（480 时代的 20-64 × 2.25）：CJK 全角字宽≈fontsize，留 10% 边距
_FONT_MIN = int(_COVER_WIDTH * 0.9 / 21.6)  # ≈45
_FONT_MAX = int(_COVER_WIDTH * 0.9 / 6.75)  # ≈144
_WRAP_AT_CHARS = 14  # 超过则拆两行（drawtext 不自动折行）
_MAX_TITLE_CHARS = 28  # 超过则截断加「…」
_SPLIT_PUNCTUATION = "，。！？；：、,.!?;:"


def extract_cover(
    video_path: Path,
    out_path: Path,
    *,
    seek_s: float = 1.5,
    title: str | None = None,
    composition_vf: str | None = None,
    font_face: Path | None = None,
) -> bool:
    """先试钩子帧（默认成片 1.5s），越界回退 1s、再回退第一帧；均失败返回 False。

    给了 title（非空白）时先试烧标题字层；字层失败（drawtext 不支持/字体缺失）
    降级为无字层截帧并 warn，仍失败才返回 False。

    `composition_vf`（A1 源截帧）：非空时作为滤镜链**前缀**叠在缩略图 scale/drawtext
    之前，用于从源素材截帧时复现成片构图（increase 填充 → 跟脸裁窗 → 输出分辨率，
    三级链由调用方拼好，见 api/export._cover_source_frame）；默认 None 时命令与旧
    形状逐字节一致。

    `font_face`：烧标题用的随包字面文件，**由调用方解析后传入**（字幕域归
    engines，infra 不许反向 import 它）。未传=没有可用字面，与「随包字体不可用」
    同一降级（warn + 无字层截帧）。
    """
    lines = _wrap_title(title) if title is not None else None
    if lines is not None:
        # 字体面由调用方解析后传进来（infra 不认识字幕域，不许反向 import engines）；
        # 未传 = 没有可用的字面，与「随包字体不可用」同一降级。
        face = font_face
        if face is None:
            _LOGGER.warning("随包字体不可用，封面标题字层降级为无字层截帧：%r", title)
        else:
            try:
                if _try_titled_cover(video_path, out_path, seek_s, face, lines, composition_vf):
                    return True
            except OSError:
                pass  # 连临时 textfile 都写不出：同样降级
            _LOGGER.warning("封面标题字层烧制失败，降级无字层截帧：%r", title)
    vf = _compose_vf(_COVER_THUMB_VF, composition_vf)
    return _seek_and_grab(video_path, out_path, seek_s, vf)


def compose_titled_image(
    image_path: Path,
    out_path: Path,
    *,
    title: str | None = None,
    font_face: Path | None = None,
    composition_vf: str | None = None,
) -> bool:
    """静态图（如 AI 备选封面）按画幅 composition_vf 合成并烧标题字层；失败返回 False。

    与视频截帧同一套字层位置与降级口径：字层缺失/烧制失败降级为无字层合成图。
    """
    lines = _wrap_title(title) if title is not None else None
    if lines is not None and font_face is not None:
        try:
            if _try_titled_image(image_path, out_path, font_face, lines, composition_vf):
                return True
        except OSError:
            pass
        _LOGGER.warning("静态封面标题字层烧制失败，降级无字层：%r", title)
    return _render_image(
        image_path, out_path, _compose_vf(_COVER_THUMB_VF, composition_vf)
    )


def _render_image(image_path: Path, out_path: Path, vf: str) -> bool:
    try:
        runner.run(
            [
                "-y",
                "-i",
                str(image_path),
                "-vf",
                vf,
                "-frames:v",
                "1",
                "-q:v",
                "4",
                str(out_path),
            ],
            timeout_s=30,
        )
    except (runner.FfmpegError, OSError):
        return False
    return out_path.is_file() and out_path.stat().st_size > 0


def _try_titled_image(
    image_path: Path,
    out_path: Path,
    font_face: Path,
    lines: list[str],
    composition_vf: str | None,
) -> bool:
    fd, name = tempfile.mkstemp(prefix=".cover-title-", suffix=".txt", dir=out_path.parent)
    os.close(fd)
    textfile = Path(name)
    try:
        textfile.write_text("\n".join(lines), encoding="utf-8")
        vf = _drawtext_vf(font_face, textfile, lines, composition_vf)
        return _render_image(image_path, out_path, vf)
    finally:
        with contextlib.suppress(OSError):
            textfile.unlink(missing_ok=True)


def _compose_vf(thumbnail_vf: str, composition_vf: str | None) -> str:
    """构图链前缀 + 缩略图链；composition_vf 为 None/空白时原样返回（旧形状逐字节一致）。"""
    if composition_vf is None or not composition_vf.strip():
        return thumbnail_vf
    return f"{composition_vf},{thumbnail_vf}"


def _seek_and_grab(video_path: Path, out_path: Path, seek_s: float, vf: str) -> bool:
    base = [
        "-vframes",
        "1",
        "-vf",
        vf,
        "-q:v",
        "4",
        "-strict",
        "unofficial",
        str(out_path),
    ]
    seeks: list[list[str]] = [["-ss", f"{seek_s:g}"]]
    if abs(seek_s - 1.0) > 1e-6:
        seeks.append(["-ss", "1"])
    seeks.append([])
    for seek in seeks:
        try:
            runner.run(["-y", *seek, "-i", str(video_path), *base], timeout_s=30)
        except runner.FfmpegError:
            continue
        if out_path.is_file():
            return True
    return False


def _wrap_title(title: str) -> list[str] | None:
    """空白标题→None（等同不烧字层）；>28 字截断加「…」；>14 字拆两行。

    拆行优先按标点（标点留上行行尾、离中点最近），无可用标点则中点硬拆；
    两行经 textfile 里的 `\\n` 交给同一个 drawtext（比两个滤镜串联少一层坐标计算）。
    """
    flat = " ".join(title.split())  # 折叠空白/换行：标题不该带原始换行进 drawtext
    if not flat:
        return None
    if len(flat) > _MAX_TITLE_CHARS:
        flat = flat[:_MAX_TITLE_CHARS] + "…"
    if len(flat) <= _WRAP_AT_CHARS:
        return [flat]
    mid = math.ceil(len(flat) / 2)
    best_cut: int | None = None
    for index, char in enumerate(flat):
        if char not in _SPLIT_PUNCTUATION:
            continue
        cut = index + 1  # 标点归上行行尾
        if cut < 3 or len(flat) - cut < 3:  # 不放 1-2 字的孤行
            continue
        if best_cut is None or abs(cut - mid) < abs(best_cut - mid):
            best_cut = cut
    cut_at = mid if best_cut is None else best_cut
    return [flat[:cut_at], flat[cut_at:]]


def _fontsize_for(lines: list[str]) -> int:
    """按出图宽反推字号：CJK 全角字宽≈fontsize，留 10% 边距，边界随宽度等比。"""
    longest = max(len(line) for line in lines)
    return max(_FONT_MIN, min(_FONT_MAX, int(_COVER_WIDTH * 0.9 / longest)))


def filter_path(path: Path) -> str:
    """滤镜串内路径转义：同 fontsdir_option 的真机验证形状（单引号 + 盘符 \\:）。"""
    return "'" + path.as_posix().replace(":", "\\:") + "'"


def _drawtext_vf(
    font_face: Path, textfile: Path, lines: list[str], composition_vf: str | None = None
) -> str:
    opts = [
        f"fontfile={filter_path(font_face)}",
        f"textfile={filter_path(textfile)}",
        f"fontsize={_fontsize_for(lines)}",
        "fontcolor=white",
        "borderw=3",
        "bordercolor=black@0.9",
        "x=(w-text_w)/2",
        "y=h-text_h-h/16",
        "line_spacing=8",
    ]
    return _compose_vf(f"{_COVER_THUMB_VF},drawtext=" + ":".join(opts), composition_vf)


def _try_titled_cover(
    video_path: Path,
    out_path: Path,
    seek_s: float,
    font_face: Path,
    lines: list[str],
    composition_vf: str | None = None,
) -> bool:
    """标题写 out_path 同目录临时 textfile，三段 seek 试烧字层；finally 删临时文件。"""
    fd, name = tempfile.mkstemp(prefix=".cover-title-", suffix=".txt", dir=out_path.parent)
    os.close(fd)
    textfile = Path(name)
    try:
        textfile.write_text("\n".join(lines), encoding="utf-8")
        vf = _drawtext_vf(font_face, textfile, lines, composition_vf)
        return _seek_and_grab(video_path, out_path, seek_s, vf)
    finally:
        # Windows 上 ffmpeg 刚退出时句柄可能未释放：清理尽力而为，不许炸掉已成功的返回值
        with contextlib.suppress(OSError):
            textfile.unlink(missing_ok=True)
