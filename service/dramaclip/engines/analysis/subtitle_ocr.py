"""硬字幕 OCR 通道：短剧自带人工校对字幕，是台词文本的视觉金标准。
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.models import OcrSegment
from dramaclip.engines.analysis.ocr_blank import BlankShadowStats, read_ink_score
from dramaclip.engines.analysis.ocr_profile import (
    OcrStageTimings,
    build_frame_profile,
)
from dramaclip.engines.analysis.transcriber import simplify
from dramaclip.infra import compute, compute_budget
from dramaclip.infra.ffmpeg import runner

_LOGGER = logging.getLogger(__name__)

_PROBE_COUNT = 10         # 字幕带定位探针帧数：台词有行间空隙，4 探针可能全落空（ep4 实证）
_MIN_FRAME_SUPPORT = 2    # 台词位置簇的最少贡献帧数：单帧密集文字是道具字据/幕墙，不是字幕通道
_SAMPLE_FPS = 1.0         # 抽帧率：短剧镜头 1.5~3s，字幕驻留普遍 ≥1s
_ROI_WIDTH = 800          # 裁剪后缩放宽（识别耗时与像素量成正比）
_DET_SIDE_LEN = _ROI_WIDTH  # 检测最长边上限：输入已限宽，禁止按短边做无信息放大
_BAND_EXPAND = 0.04       # 字幕带上下各扩 4% 画面高，容納描边/阴影
_LINE_PITCH_MAX = 0.16    # 两行字幕行距上限（行高 0.094–0.108 + 行间）：带包络吸收相邻台词簇的判据
_LINE_STROKE_MARGIN = 0.008  # 逐行擦除框的描边余量（≈15px@1920）：贴字不贴带
_LINE_H_MIN = 0.03        # 台词行框高度下限：切镜半帧的标点残迹不够一行字
_LINE_H_MAX = 0.13        # 上限：真机 10 集实测最宽一档 0.108，两行合并/幕墙聚合 ≥0.15
_HEAD_PAD_S = 0.5         # 字幕条起点向前补（采样间隔一半；邻条间距的一半封顶，见 _merge_runs）
_TAIL_PAD_S = 1.0         # 字幕条结尾向后补（采样间隔 + 消失延迟；同样受邻条间距封顶）
_MERGE_RATIO = 0.85       # 相邻帧文本相似度阈值（OCR 抖动容差）
_MAX_SAMPLE_FRAMES = 7200       # 1fps 抽帧帽（2 小时）：长视频不再无限落盘（P1-15）
_MAX_OCR_CHARS = 200_000   # 单集 OCR 字符预算：到帽即停，ASR 仍全量覆盖
_OCR_CHUNK_S = 300.0       # 每 5 分钟一块抽帧，块内识别后立即删帧
_OCR_CHUNK_FRAMES = 300    # 1fps 下与 _OCR_CHUNK_S 对齐
_MIN_BAR_CHARS = 2        # 字幕条最短字数：单字残条=切镜半帧噪声
# 引擎代际标记：跨轮缓存按它判新旧；-r4=检测不再放大窄字幕条，并按坐标恢复阅读顺序
ENGINE_TAG = "rapidocr3-ppocrv6-r4"
# 回执只在首个引擎跑出终态后记一条（detect_band / extract 各会构造一次）。
_OCR_REPORT_LOGGED = False

# OCR 单帧结果：文本 + 归一化位置（top, bottom, score, left, right）。
# x 坐标为后加字段；测试手工构造的短元组按零宽度保持兼容。
FrameBox = (
    tuple[str, float, float, float]
    | tuple[str, float, float, float, float]
    | tuple[str, float, float, float, float, float]
)
FrameResult = list[FrameBox]
OcrCallable = Callable[[str], FrameResult]


@dataclass(frozen=True)
class _Band:
    """字幕带（画面高度归一化区间）。"""

    top: float
    bottom: float

    def __post_init__(self) -> None:
        # OCR 框坐标来自 numpy（rapidocr 3.x 返回 float32），max/min 复合运算后
        # 依旧是 np.float32——落库走裸 dict 的 json.dumps 不认识它（真机 2026-10-20
        # 十集连挂）。在唯一构造点统一收成 python float。
        object.__setattr__(self, "top", float(self.top))
        object.__setattr__(self, "bottom", float(self.bottom))


@dataclass
class _Cluster:
    """同一纵向位置上的候选框，以及贡献它们的探针帧（帧数=通道强度）。"""

    anchor: float
    frames: set[int] = field(default_factory=set)
    spots: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class _Run:
    """一条字幕条的原始驻留区间（首末采样帧）与逐帧置信，补时前不含边界兜底。"""

    text: str
    start: float
    end: float
    confs: list[float] = field(default_factory=list)


def detect_band(
    video_path: Path,
    work_dir: Path,
    *,
    duration_s: float,
    ocr: OcrCallable | None = None,
    device: str | None = None,
    compute_sink: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[float, float] | None:
    """探测台词字幕带位置（top/bottom 占帧高比例），供导出遮罩定位。"""
    work_dir.mkdir(parents=True, exist_ok=True)
    if ocr is None:
        ocr = _rapidocr(device, compute_sink)
    probes = _probe_frames(video_path, work_dir, duration_s, ocr)
    band = _pick_band([boxes for _t, boxes in probes])
    if band is None:
        return None
    return (float(band.top), float(band.bottom))


def extract_subtitles(
    video_path: Path,
    work_dir: Path,
    *,
    duration_s: float,
    ocr: OcrCallable | None = None,
    band: tuple[float, float] | None = None,
    cancel: threading.Event | None = None,
    max_frames: int = _MAX_SAMPLE_FRAMES,
    max_chars: int = _MAX_OCR_CHARS,
    device: str | None = None,
    compute_sink: Callable[[dict[str, Any]], None] | None = None,
    workers: int | None = None,
) -> tuple[list[OcrSegment], tuple[float, float] | None, list[tuple[float, float]] | None]:
    """抽取全集硬字幕条，并回传 (segments, band, 行框列表)。

    ocr 可注入（测试）；band 可传入已探测的字幕带（原样回传，行框未知为 None）。
    band/行框是覆盖数据链的起点：调用方落库 episode_analysis.subtitle_band，编码端
    delogo 逐行擦除、烧录字幕带内压位。未探到带时 band/行框均为 None（NULL 语义：
    无硬字幕带/未探测，消费端一律回退现状）。
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    if ocr is None:
        ocr = _rapidocr(device, compute_sink)
    picked_band: _Band | None = None
    lines: list[_Band] | None = None
    try:
        if band is not None:
            picked_band = _Band(top=band[0], bottom=band[1])
        if picked_band is None:
            probes = _probe_frames(video_path, work_dir, duration_s, ocr, cancel=cancel)
            candidates = _dialogue_candidates([boxes for _t, boxes in probes])
            picked_band = _band_from(candidates)
            lines = _cluster_lines(candidates, picked_band)
        if picked_band is None:
            _LOGGER.info("未定位到字幕带，跳过 OCR 通道：%s", video_path.name)
            return [], None, None

        results_by_index, _chars_used, _budget_hit = _recognize_frames(
            video_path,
            work_dir,
            picked_band,
            duration_s=duration_s,
            ocr=ocr,
            max_frames=max_frames,
            max_chars=max_chars,
            cancel=cancel,
            workers=workers,
        )
        line_rects = (
            [(float(b.top), float(b.bottom)) for b in lines] if lines is not None else None
        )
        ordered_results = [
            (index / _SAMPLE_FPS, results_by_index[index])
            for index in sorted(results_by_index)
        ]
        return (
            _merge_runs(ordered_results),
            (float(picked_band.top), float(picked_band.bottom)),
            line_rects,
        )
    finally:
        # 成功、失败、取消都必须清走临时帧；探针帧同样不留。
        shutil.rmtree(work_dir / "ocr_frames", ignore_errors=True)
        for probe in work_dir.glob("_ocr_probe_*.jpg"):
            probe.unlink(missing_ok=True)


def _recognize_frames(
    video_path: Path,
    work_dir: Path,
    band: _Band,
    *,
    duration_s: float,
    ocr: OcrCallable,
    max_frames: int,
    max_chars: int,
    cancel: threading.Event | None,
    workers: int | None = None,
) -> tuple[dict[int, FrameResult], int, bool]:
    """分块抽帧并有界在途识别；返回逐帧结果、已用字符与是否触顶。"""
    results_by_index: dict[int, FrameResult] = {}
    chars_used = 0
    budget_hit = False
    timings = OcrStageTimings()
    blank_shadow = BlankShadowStats()

    def _recognize(
        indexed: tuple[int, Path],
    ) -> tuple[int, FrameResult, float | None]:
        index, frame = indexed
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        ink_score = read_ink_score(frame)
        boxes = list(ocr(str(frame)))
        return index, boxes, ink_score

    processed = 0
    if workers is None:
        workers = compute_budget.ocr_workers()
    wall_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for chunk in _iter_sample_frame_chunks(
            video_path,
            work_dir,
            band,
            duration_s=duration_s,
            max_frames=max_frames,
            cancel=cancel,
            timings=timings,
        ):
            remaining = max_frames - processed
            items = iter(chunk[:remaining])
            pending: dict[
                Future[tuple[int, FrameResult, float | None]], None
            ] = {}

            def submit_one(
                items: Iterator[tuple[int, Path]] = items,
                pending: dict[
                    Future[tuple[int, FrameResult, float | None]], None
                ] = pending,
                pool: ThreadPoolExecutor = pool,
            ) -> bool:
                try:
                    item = next(items)
                except StopIteration:
                    return False
                pending[pool.submit(_recognize, item)] = None
                return True

            for _ in range(min(workers, remaining)):
                if not submit_one():
                    break
            while pending:
                done, _not_done = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    pending.pop(future, None)
                    index, boxes, ink_score = future.result()
                    if cancel is not None and cancel.is_set():
                        raise runner.FfmpegError("已取消", cancelled=True)
                    frame_chars = sum(
                        len(_strip_punctuation(str(box[0]))) for box in boxes
                    )
                    blank_shadow.add(ink_score, has_text=frame_chars > 0)
                    if chars_used + frame_chars > max_chars:
                        budget_hit = True
                        break
                    chars_used += frame_chars
                    results_by_index[index] = boxes
                    processed += 1
                    # 预算正好用尽也是用尽：再补交就是白跑一帧（真跑 ocr 时白烧一次推理，
                    # 预算越小越显眼——4 字预算下多提交的第 5 帧）。用「已用 + 下一帧最小
                    # 可能贡献」不成立（下一帧内容未知），只按「已用 >= 预算」判：宁可少跑
                    # 一帧，也不在预算尽头再开一次工。
                    if processed < max_frames and chars_used < max_chars:
                        submit_one()
                if budget_hit or processed >= max_frames:
                    for future in pending:
                        future.cancel()
                    break
            if budget_hit or processed >= max_frames:
                break
    if budget_hit:
        _LOGGER.warning(
            "OCR 预算触顶（frames=%d/%d, chars=%d/%d）：停止后续帧，"
            "台词仍由 ASR 全量覆盖",
            processed,
            max_frames,
            chars_used,
            max_chars,
        )
    if processed:
        infer_seconds = float(getattr(ocr, "infer_seconds", 0.0))
        _LOGGER.info(
            "OCR 耗时：帧=%d workers=%d 总墙钟=%.1fs 推理累计=%.1fs "
            "抽帧=%.1fs 平均推理=%.0fms/帧",
            processed,
            workers,
            time.perf_counter() - wall_start,
            infer_seconds,
            timings.extract_seconds,
            1000.0 * infer_seconds / processed,
        )
        shadow_log = blank_shadow.format_log()
        if shadow_log:
            _LOGGER.info(shadow_log)
    return results_by_index, chars_used, budget_hit


def _probe_frames(
    video_path: Path,
    work_dir: Path,
    duration_s: float,
    ocr: OcrCallable,
    *,
    cancel: threading.Event | None = None,
) -> list[tuple[float, FrameResult]]:
    """全帧检测探针帧：返回 (时刻, 全帧结果)。"""
    out: list[tuple[float, FrameResult]] = []
    for index in range(_PROBE_COUNT):
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        second = duration_s * (index + 0.5) / _PROBE_COUNT  # 错位取样，避开片头片尾
        frame = _extract_frame(video_path, work_dir, second, cancel=cancel)
        if frame is None:
            continue
        try:
            boxes = list(ocr(str(frame)))
        finally:
            frame.unlink(missing_ok=True)
        out.append((second, boxes))
    return out


def _dialogue_candidates(probes: list[FrameResult]) -> list[tuple[float, float]]:
    """探针帧里的台词字幕行位置。

    台词字幕是「跨帧持续出现在同一位置、文字逐帧更换」的通道，据此做两类排除：
    1) 常驻横幅——同一段文字几乎每帧都在同一位置（片头免责声明/剧名条）；
    2) 单帧道具文字——整页字据/竖排题片只在那一帧出现，却一次给出十几个框。
       按框数投票时它盖过跨帧的真台词（2026-10-09 真机 ep6：8 个框的一帧字据
       把带定到 0.37-0.77，delogo 糊脸，底部真台词一字未擦、采样也裁错区域）。
    """
    persistent = _persistent_spots(probes)
    spots = sorted(
        (float(box[1]), float(box[2]), frame_index)
        for frame_index, boxes in enumerate(probes)
        for box in boxes
        if (round(float(box[1]), 2), round(float(box[2]), 2)) not in persistent
    )
    clusters: list[_Cluster] = []
    for top, bottom, frame_index in spots:
        if clusters and top - clusters[-1].anchor <= _BAND_EXPAND * 2:
            cluster = clusters[-1]
        else:
            cluster = _Cluster(anchor=top)
            clusters.append(cluster)
        cluster.frames.add(frame_index)
        cluster.spots.append((top, bottom))
    return [
        spot
        for cluster in clusters
        if len(cluster.frames) >= _MIN_FRAME_SUPPORT
        for spot in cluster.spots
    ]


def _persistent_spots(probes: list[FrameResult]) -> set[tuple[float, float]]:
    """几乎每帧都在同一位置的常驻横幅（同文本同位置，不是台词）。"""
    by_text: dict[str, list[tuple[float, float]]] = {}
    for boxes in probes:
        for box in boxes:
            text, top, bottom = str(box[0]), float(box[1]), float(box[2])
            by_text.setdefault(text, []).append((round(top, 2), round(bottom, 2)))
    return {
        spot
        for spots in by_text.values()
        if len(spots) >= max(2, len(probes) - 1)
        for spot in spots
    }


def _band_from(candidates: list[tuple[float, float]]) -> _Band | None:
    """台词行位置 → 单一包络带（中位锚点聚类，供采样裁剪与 ASS 压位）。

    中位锚只圈出**主台词行**（±0.08）；两行字幕的第二行 top 距锚常超此窗
    （行高 0.094–0.108 + 行间），会被整行落在带外——真机 2026-11-13 成片体检
    112s 残字在带外沿即此形态。故锚定后再做**行距吸收**：与当前包络垂直距离
    ≤ 一个行距（_LINE_PITCH_MAX）的相邻台词簇并入，迭代到不动点；远处的
    花字/道具簇（中屏装饰与字幕带隔半个画面）不吸附。
    """
    if not candidates:
        return None
    tops = sorted(top for top, _b in candidates)
    anchor = tops[len(tops) // 2]  # 中位数位置为字幕带锚点
    envelope = [
        (top, bottom) for top, bottom in candidates if abs(top - anchor) <= _BAND_EXPAND * 2
    ]
    changed = True
    while changed:
        band_top = min(top for top, _b in envelope)
        band_bottom = max(bottom for _t, bottom in envelope)
        changed = False
        for cand in candidates:
            if cand in envelope:
                continue
            if band_top - _LINE_PITCH_MAX <= cand[0] <= band_bottom + _LINE_PITCH_MAX:
                envelope.append(cand)
                changed = True
    top = min(top for top, _b in envelope)
    bottom = max(bottom for _t, bottom in envelope)
    return _Band(max(0.0, top - _BAND_EXPAND), min(1.0, bottom + _BAND_EXPAND))


def _pick_band(probes: list[FrameResult]) -> _Band | None:
    """定位台词字幕带：跨帧持续出现的位置簇（常驻横幅与单帧道具文字已排除）。
    """
    return _band_from(_dialogue_candidates(probes))


def line_is_caption_row(rect: tuple[float, float]) -> bool:
    """共享形状谓词：这条框像不像**一行**台词字幕。

    位置不能当信任判据——横屏剧把硬字幕烧在画面中部也是真字幕，用它做闸等于
    把这类剧永久判成「不覆盖」（2026-10-09 业主裁决：覆盖优先于位置禁令）。
    能当判据的是形状：真台词行框高在真机 10 集上落 0.094–0.108，而误检聚合
    （两行 OCR 合并、片头字幕墙、道具字据整页）翻倍到 0.15 以上；下限挡切镜
    半帧采到的标点残迹。生产者（_cluster_lines）与消费端（export 存量再夹）
    共用它，两边永不漂移。
    """
    height = float(rect[1]) - float(rect[0])
    return _LINE_H_MIN <= height <= _LINE_H_MAX


def line_in_dialogue_band(
    rect: tuple[float, float], band: tuple[float, float], tol: float = _BAND_EXPAND
) -> bool:
    """共享谓词：行框中心落在台词带内（含容差）才算台词行。

    生产者（_cluster_lines）与消费端（export 读取存量行框）必须用同一个
    判定——竖排花字人物卡/道具招幌是画面真实文字，但不是台词字幕，
    禁止进擦除集（2026-10-07 审计：ep9「芋萬」招幌、ep1/ep6 花字卡）。
    """
    center = (float(rect[0]) + float(rect[1])) / 2
    return (band[0] - tol) <= center <= (band[1] + tol)


def _cluster_lines(
    candidates: list[tuple[float, float]],
    band: _Band | tuple[float, float] | None = None,
) -> list[_Band]:
    """台词行位置 → 逐行框（top 间距超阈值即分行），供 delogo 逐行擦除。

    行级矩形比整带紧：不擦行间空隙与带边缘的画面，涂抹痕迹更小
    （2026-10-07 业主追加：只对检测到的文字行做擦除）。
    行框余量是**描边级**（_LINE_STROKE_MARGIN≈15px），不吃 _BAND_EXPAND——
    那是整带包络用的常量，套到逐行框上会把矩形撑到文字的 3 倍高（审计实测：
    236px 擦除框够到人物嘴部）。
    band 给定时，行框中心不在台词带内的簇（竖排花字/道具招幌）整簇剔除；
    形状不像一行台词的（`line_is_caption_row`）同样剔除。
    """
    if not candidates:
        return []
    band_rect: tuple[float, float] | None = None
    if band is not None:
        band_rect = (band.top, band.bottom) if isinstance(band, _Band) else band
    tops = sorted(top for top, _b in candidates)
    anchors = [tops[0]]
    for top in tops[1:]:
        if top - anchors[-1] > _BAND_EXPAND * 2:
            anchors.append(top)
    lines: list[_Band] = []
    for anchor in anchors:
        same = [(t, b) for t, b in candidates if abs(t - anchor) <= _BAND_EXPAND * 2]
        if not same:
            continue
        top = min(t for t, _b in same)
        bottom = max(b for _t, b in same)
        rect = _Band(
            max(0.0, top - _LINE_STROKE_MARGIN), min(1.0, bottom + _LINE_STROKE_MARGIN)
        )
        if band_rect is not None and not line_in_dialogue_band(
            (rect.top, rect.bottom), band_rect
        ):
            continue
        if not line_is_caption_row((rect.top, rect.bottom)):
            _LOGGER.info("行框形状不像一行台词，剔除不擦：%.3f-%.3f", rect.top, rect.bottom)
            continue
        lines.append(rect)
    return lines


def _extract_frame(
    video_path: Path, work_dir: Path, at: float, cancel: threading.Event | None = None
) -> Path | None:
    """抽单张探针帧（字幕带定位用）：缩到 _ROI_WIDTH 宽，像素量降一半以上。

    行框按帧高比例归一化（top/bottom ÷ 图片高），等比缩放不改比例；OCR 输入
    从 1080p 全帧（0.91s/帧）降到 800 宽（0.40s/帧），探针 10 帧省约 5 秒。
    """
    out_path = work_dir / f"_ocr_probe_{at:.2f}.jpg"
    try:
        runner.run(
            [
                "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{at:.3f}", "-i", str(video_path),
                "-vf", f"scale={_ROI_WIDTH}:-2",
                "-frames:v", "1", str(out_path),
            ],
            timeout_s=120,
            cancel=cancel,
        )
    except runner.FfmpegError:
        if cancel is not None and cancel.is_set():
            raise  # 取消如实上抛；普通失败维持「探针缺帧继续」的旧语义
        return None
    return out_path if out_path.is_file() else None


def _iter_sample_frame_chunks(
    video_path: Path,
    work_dir: Path,
    band: _Band,
    *,
    duration_s: float,
    max_frames: int,
    cancel: threading.Event | None = None,
    timings: OcrStageTimings | None = None,
) -> Iterator[list[tuple[int, Path]]]:
    """按 5 分钟一块抽帧并裁剪字幕带；每块识别后由调用方删帧。"""
    out_dir = work_dir / "ocr_frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    crop = (
        f"crop=iw:ih*{(band.bottom - band.top) * 100:.0f}/100:0:ih*{band.top * 100:.0f}/100,"
        f"scale={_ROI_WIDTH}:-1"
    )
    produced = 0
    chunk_index = 0
    try:
        while produced < max_frames and chunk_index * _OCR_CHUNK_S < duration_s:
            if cancel is not None and cancel.is_set():
                raise runner.FfmpegError("已取消", cancelled=True)
            for old in out_dir.glob("f*.jpg"):
                old.unlink(missing_ok=True)
            start_s = chunk_index * _OCR_CHUNK_S
            chunk_s = min(_OCR_CHUNK_S, duration_s - start_s)
            cap = min(_OCR_CHUNK_FRAMES, max_frames - produced)
            extract_started = time.perf_counter()
            runner.run(
                [
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-ss", f"{start_s:.3f}", "-t", f"{chunk_s:.3f}",
                    "-i", str(video_path),
                    "-vf", f"fps={_SAMPLE_FPS},{crop}",
                    "-frames:v", str(cap),
                    str(out_dir / "f%04d.jpg"),
                ],
                timeout_s=600,
                cancel=cancel,
            )
            if timings is not None:
                timings.add_extract(time.perf_counter() - extract_started)
            frames = sorted(
                out_dir.glob("f*.jpg"),
                key=lambda p: int(p.stem[1:]) if p.stem[1:].isdigit() else 0,
            )
            if not frames:
                break
            indexed = [(produced + offset, frame) for offset, frame in enumerate(frames)]
            produced += len(indexed)
            yield indexed
            chunk_index += 1
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def _merge_runs(results: list[tuple[float, FrameResult]]) -> list[OcrSegment]:
    """相邻帧同文本合并为字幕条，再把驻留窗按「邻条中点」收口。

    补时（头 0.5s/尾 1.0s）是给 1fps 采样的起止误差兜底的，但逐条独立补必然过界：
    台词连着念时条间隔就是采样间隔 1s，两条补量合计 1.5s（真机 ep1 28 条里 13 对
    重叠——重叠窗污染落库数据，热词挖掘按条取词会把一句切成两个候选，融合端也会把
    下刀点判给两条）。改法不是把常量调小（那是拍阈值，空白间隔的兜底会一起削掉），
    而是按邻条位置划分间隔：各让一半，重叠在构造上不可能，隔了空白帧的照旧补满。
    """
    frame_texts = _frame_texts(results)
    runs = _collect_runs(frame_texts)
    profile = build_frame_profile(frame_texts, similar=_similar)
    if profile.frames:
        _LOGGER.info(
            "OCR 帧画像：采样 %d，空白 %d，有字 %d，事后同文稳定帧 %d"
            "（占有字 %.1f%% / 全部 %.1f%%，仅统计未跳过），字词 %d，字幕条 %d",
            profile.frames,
            profile.empty_frames,
            profile.text_frames,
            profile.stable_frames,
            100.0 * profile.stable_ratio_text,
            100.0 * profile.stable_ratio_all,
            profile.chars,
            len(runs),
        )
    segments: list[OcrSegment] = []
    for index, run in enumerate(runs):
        head = _HEAD_PAD_S
        tail = _TAIL_PAD_S
        if index > 0:
            head = min(head, (run.start - runs[index - 1].end) / 2)
        if index + 1 < len(runs):
            tail = min(tail, (runs[index + 1].start - run.end) / 2)
        segments.append(
            OcrSegment(
                start=round(max(0.0, run.start - head), 3),
                end=round(run.end + tail, 3),
                text=run.text,
                conf=round(sum(run.confs) / len(run.confs), 3) if run.confs else 1.0,
                engine=ENGINE_TAG,
            )
        )
    return segments


def _box_left(box: FrameBox) -> float:
    return float(box[4]) if len(box) > 4 else 0.0


def _box_right(box: FrameBox) -> float:
    return float(box[5]) if len(box) > 5 else _box_left(box)


def _group_lines(boxes: FrameResult) -> list[FrameResult]:
    """按视觉行聚类；同一行框纵向重叠通常超过较短框高度的一半。"""
    lines: list[dict[str, Any]] = []
    for box in sorted(boxes, key=lambda item: (item[1] + item[2]) / 2):
        top, bottom = float(box[1]), float(box[2])
        height = max(bottom - top, 1e-6)
        for line in lines:
            overlap = min(bottom, line["bottom"]) - max(top, line["top"])
            min_height = min(height, line["bottom"] - line["top"])
            if overlap >= 0.5 * min_height:
                line["top"] = min(line["top"], top)
                line["bottom"] = max(line["bottom"], bottom)
                line["boxes"].append(box)
                break
        else:
            lines.append({"top": top, "bottom": bottom, "boxes": [box]})
    return [
        sorted(line["boxes"], key=_box_left)
        for line in sorted(lines, key=lambda item: item["top"])
    ]


def _remove_overlap_prefix(merged: str, part: str) -> str:
    """相邻检测框在 x 上重叠时，去掉 part 与已拼接文本后缀重复的前缀字。"""
    max_overlap = min(len(merged), len(part))
    for size in range(max_overlap, 0, -1):
        if merged.endswith(part[:size]):
            return part[size:]
    return part


def _join_line_boxes(boxes: FrameResult) -> str:
    merged = ""
    previous: FrameBox | None = None
    for box in boxes:
        part = str(box[0])
        if previous is not None and len(box) > 5 and len(previous) > 5:
            overlap_x = min(_box_right(previous), _box_right(box)) - max(
                _box_left(previous), _box_left(box)
            )
            min_width = min(
                _box_right(previous) - _box_left(previous),
                _box_right(box) - _box_left(box),
            )
            if overlap_x > 0.08 * max(min_width, 1e-6):
                part = _remove_overlap_prefix(merged, part)
        merged += part
        previous = box
    return merged


def _frame_texts(results: list[tuple[float, FrameResult]]) -> list[tuple[float, str, float]]:
    """逐帧文本：多行按纵向、同行按横向与重叠边界去重后拼接。"""
    out: list[tuple[float, str, float]] = []
    for t0, boxes in results:
        if not boxes:
            out.append((t0, "", 0.0))
            continue
        text = "".join(_join_line_boxes(line) for line in _group_lines(boxes))
        text = _strip_punctuation(simplify(text))
        conf = sum(box[3] for box in boxes) / len(boxes)
        out.append((t0, text, float(conf)))
    return out


def _strip_punctuation(text: str) -> str:
    """只留字词，标点/符号/空白一律剥掉。

    OCR 会把字幕描边、引号、波浪线读成「～，。」这类碎符号，还逐帧抖动——标点参与
    相似度判据时，同一条字幕会因碎符号掉到阈值以下裂成两条（真机 ep1 42~43s 实测
    原文 0.80、去标点 0.96）。文本真相归 ASR（融合分工），OCR 条里的标点既不是台词
    也不是证据，留着只会裂条、被当补字灌进字流，并跟着热词挖掘进下一轮转写。
    """
    return "".join(char for char in text if char.isalnum())


def _collect_runs(frame_texts: list[tuple[float, str, float]]) -> list[_Run]:
    """帧文本流 → 字幕条（同文本连续帧合并）；空白帧关条，单字残条丢弃。"""
    runs: list[_Run] = []
    open_run = False
    for t0, text, conf in frame_texts:
        if not text:
            open_run = False
            continue
        if open_run and _similar(text, runs[-1].text):
            run = runs[-1]
            run.end = t0
            run.confs.append(conf)
            if len(text) > len(run.text):
                run.text = text
        else:
            runs.append(_Run(text=text, start=t0, end=t0, confs=[conf]))
        open_run = True
    # 单字残条 = 快速切镜采到半帧字幕，只会污染融合对齐，整条丢弃
    return [run for run in runs if len(run.text) >= _MIN_BAR_CHARS]


def _similar(a: str, b: str) -> bool:
    return a == b or SequenceMatcher(None, a, b).ratio() >= _MERGE_RATIO


# ---- OCR 算力档：auto 优先 DirectML，初始化或推理失败回 CPU ----
# 2026-12-08 曾按 M4000 + CUDA EP 实测无收益（1191ms vs 1136ms/帧）固定 CPU；
# DirectML 是覆盖 N/A/I 与核显的跨厂商通用后端，同机 PP-OCRv6 字幕样例实测
# DML 显著快于 CPU 且文本一致（合成样例，真实帧/并发基准待补），故改为 auto
# 优先 DML。OCR 是可降级增强通道，不做 ASR/TTS 那种显式 gpu 硬承诺。
_OCR_COMPONENT = "analysis.ocr"
_GPU_BACKEND = "dml"

# 进程级 GPU 熔断原因：OCR 每次提取都会新建引擎，DML 在某集初始化/首帧失败后，
# 后续集直接走 CPU，不重复踩同一驱动/算子坑；空串表示尚未发生 GPU 失败。
_gpu_disabled_reason = ""
_LAST_REPORT: dict[str, Any] | None = None


def _device_intent(device: str | None) -> str:
    """OCR 只保留 auto/cpu 两档意图。

    gpu/cuda/dml/xpu 等请求在本增强通道统一按 auto 处理：愿意优先 GPU，但接受
    回退（compute 的 fallback 不变量也只允许 requested=auto）。非法值仍由
    normalize_requested 抛 ValueError，不静默吞掉配置错误。
    """
    requested = compute.normalize_requested(device or "auto")
    return "cpu" if requested == "cpu" else "auto"


def _dml_available() -> bool:
    """onnxruntime-directml 轮且系统具备 D3D12 设备时，DML EP 才在可用列表。"""
    try:
        import onnxruntime as ort
    except ImportError:
        return False
    return "DmlExecutionProvider" in ort.get_available_providers()


def _gpu_session_attached(engine: Any) -> bool | None:
    """复核 det/cls/rec 会话是否真的接受 DML provider。

    RapidOCR 在 EP 初始化失败时可能只告警并静默回落 CPU；能读到会话 provider
    列表时据此判否。rapidocr 内部属性跨版本可能变，一个会话都读不到时返回
    None（不武断回退，交给首次真实推理的异常兜底）。
    """
    session_lists: list[list[str]] = []
    for attr in ("text_det", "text_cls", "text_rec"):
        session = getattr(getattr(engine, attr, None), "session", None)
        getter = getattr(session, "get_providers", None)
        if callable(getter):
            try:
                session_lists.append([str(name) for name in getter()])
            except Exception:  # noqa: BLE001 - 仅观测，不影响识别主路径
                continue
    if not session_lists:
        return None
    return all("DmlExecutionProvider" in providers for providers in session_lists)


def _build_engine(use_dml: bool) -> Any:
    from rapidocr import RapidOCR

    # 探针帧和字幕带都已缩放到 _ROI_WIDTH。RapidOCR 默认 limit_type=min/736 会把
    # 800×约120 的窄字幕条放大到约 4928×736，放大插值不恢复细节却显著增加检测耗时。
    params: dict[str, Any] = {
        "Det.limit_type": "max",
        "Det.limit_side_len": _DET_SIDE_LEN,
    }
    if use_dml:
        # 点路径配置（RapidOCR 3.x ParseParams）；use_dml 仅 directml 轮可兑现，
        # provider_config 在 EP 缺失时会告警，_gpu_session_attached 再复核一次。
        params["EngineConfig.onnxruntime.use_dml"] = True
    return RapidOCR(params=params)


def _normalize_result(result: Any, image_path: str) -> FrameResult:
    """RapidOCROutput（boxes/txts/scores）归一化为 FrameResult。"""
    txts = getattr(result, "txts", None)
    boxes = getattr(result, "boxes", None)
    scores = getattr(result, "scores", None)
    if txts is None or boxes is None or scores is None or len(txts) == 0:
        return []
    width, height = _image_size(image_path)
    return [
        (
            str(text),
            min(point[1] for point in box) / height,
            max(point[1] for point in box) / height,
            float(score),
            min(point[0] for point in box) / width,
            max(point[0] for point in box) / width,
        )
        for text, box, score in zip(txts, boxes, scores, strict=False)
    ]


class _RapidOcrCall:
    """懒构造 RapidOCR：auto 优先 DML，初始化/运行失败熔断并回 CPU 重试。

    抽帧线程池会并发调用同一实例：降级重建在锁内双检，避免每个失败线程各建一个
    CPU 引擎。compute 回执只在首个终态（DML 成功 / 已回退 CPU / 强制 CPU /
    本机无 DML）发出一次，并可经 sink 透传给作业 meta。
    """

    def __init__(
        self,
        device: str | None,
        sink: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        self._intent = _device_intent(device)
        self._sink = sink
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._clock_lock = threading.Lock()
        self._infer_seconds = 0.0
        self._engine: Any = None
        self._backend = ""
        self._absent_reason = ""
        self._fallback_reason = ""
        self._report_sent = False

    def _select_gpu(self) -> bool:
        if self._intent != "auto":
            return False
        if _gpu_disabled_reason:
            # 进程内此前已失败过：本集直接 CPU，并沿用同一回退原因。
            self._fallback_reason = _gpu_disabled_reason
            return False
        if not _dml_available():
            self._absent_reason = (
                "DmlExecutionProvider 不可用：需 onnxruntime-directml 运行时与 D3D12 显卡驱动"
            )
            return False
        return True

    def _mark_gpu_failure(self, detail: str) -> None:
        global _gpu_disabled_reason
        reason = detail[:300]
        _gpu_disabled_reason = reason
        self._fallback_reason = reason

    def _ensure(self) -> tuple[Any, str]:
        if self._engine is not None:
            return self._engine, self._backend
        with self._lock:
            if self._engine is not None:
                return self._engine, self._backend
            if self._select_gpu():
                try:
                    engine = _build_engine(True)
                    if _gpu_session_attached(engine) is False:
                        raise RuntimeError("DmlExecutionProvider 未挂到 OCR 会话")
                    self._engine, self._backend = engine, _GPU_BACKEND
                except Exception as exc:  # noqa: BLE001 - 初始化失败必须回 CPU
                    self._mark_gpu_failure(
                        f"DML 初始化失败：{type(exc).__name__}: {exc}"
                    )
                    _LOGGER.warning("OCR DML 不可用，回退 CPU：%s", self._fallback_reason)
                    self._engine = _build_engine(False)
                    self._backend = "cpu"
            else:
                self._engine = _build_engine(False)
                self._backend = "cpu"
            return self._engine, self._backend

    @property
    def infer_seconds(self) -> float:
        return self._infer_seconds

    def _run_engine(self, engine: Any, image_path: str) -> Any:
        started = time.perf_counter()
        try:
            return engine(image_path)
        finally:
            elapsed = time.perf_counter() - started
            with self._clock_lock:
                self._infer_seconds += elapsed

    def __call__(self, image_path: str) -> FrameResult:
        engine, backend = self._ensure()
        if backend == _GPU_BACKEND:
            # 同一 DML 会话被帧线程池并发调用时，部分驱动会在原生层直接崩溃，
            # 语言层异常回退接不住；DML 推理连同失败后的重建重试整体串行。
            with self._infer_lock:
                return self._invoke(engine, backend, image_path)
        return self._invoke(engine, backend, image_path)

    def _invoke(
        self, engine: Any, backend: str, image_path: str
    ) -> FrameResult:
        try:
            result = self._run_engine(engine, image_path)
        except Exception as exc:
            if backend != _GPU_BACKEND:
                raise
            with self._lock:
                if self._backend == _GPU_BACKEND:
                    self._mark_gpu_failure(
                        f"DML 推理失败：{type(exc).__name__}: {exc}"
                    )
                    _LOGGER.warning(
                        "OCR DML 推理异常，本帧回退 CPU 重试：%s",
                        self._fallback_reason,
                    )
                    self._engine = _build_engine(False)
                    self._backend = "cpu"
                cpu_engine = self._engine
            # CPU 也失败则原样抛出，由外层既有边界按「OCR 失败不阻塞」处理。
            result = self._run_engine(cpu_engine, image_path)
            self._send_report("cpu")
            return _normalize_result(result, image_path)

        self._send_report(backend)
        return _normalize_result(result, image_path)

    def _send_report(self, backend: str) -> None:
        global _OCR_REPORT_LOGGED, _LAST_REPORT
        with self._lock:
            if self._report_sent:
                return
            self._report_sent = True
            intent = self._intent
            fallback_reason = self._fallback_reason
            absent_reason = self._absent_reason

        if intent == "cpu":
            report = compute.ComputeReport(
                component=_OCR_COMPONENT,
                requested="cpu",
                resolved="cpu",
                actual="cpu",
            )
        elif fallback_reason:
            # 试过 DML（初始化/挂载/运行期失败）才回 CPU：符合 compute 的
            # auto + GPU resolved + fallback=true 不变量。
            report = compute.ComputeReport(
                component=_OCR_COMPONENT,
                requested="auto",
                resolved=_GPU_BACKEND,
                actual="cpu",
                fallback=True,
                reason=fallback_reason,
            )
        elif backend == _GPU_BACKEND:
            report = compute.ComputeReport(
                component=_OCR_COMPONENT,
                requested="auto",
                resolved=_GPU_BACKEND,
                actual=_GPU_BACKEND,
            )
        else:
            # auto 但本机没有 DML EP：这是正常选型到 CPU，不是 GPU 失败回退。
            report = compute.ComputeReport(
                component=_OCR_COMPONENT,
                requested="auto",
                resolved="cpu",
                actual="cpu",
                reason=absent_reason or "dml-unavailable",
            )

        data = report.to_dict()
        _LAST_REPORT = data
        if not _OCR_REPORT_LOGGED:
            _OCR_REPORT_LOGGED = True
            _LOGGER.info("OCR 算力回执: %s", data)
        if self._sink is not None:
            try:
                self._sink(data)
            except Exception:  # noqa: BLE001 - 回执旁路不得影响识别
                _LOGGER.debug("OCR compute 回执回调失败", exc_info=True)


def last_compute_report() -> dict[str, Any] | None:
    """最近一次 OCR 算力回执（测试与无 sink 调用方诊断用）。"""
    return _LAST_REPORT


def _rapidocr(
    device: str | None = None,
    sink: Callable[[dict[str, Any]], None] | None = None,
) -> OcrCallable:
    """构造 OCR 调用（rapidocr 3.x / PP-OCRv6，输出归一化为 FrameResult）。

    引擎加载与首次试跑是懒的（首次抽帧）：设备探测和 DML→CPU 回退发生在有帧
    可跑的分析作业内；测试注入 ocr 时不会加载 onnxruntime。
    """
    return _RapidOcrCall(device, sink)


def _image_size(image_path: str) -> tuple[float, float]:
    from PIL import Image  # rapidocr 已依赖 pillow

    with Image.open(image_path) as image:
        return float(image.width), float(image.height)
