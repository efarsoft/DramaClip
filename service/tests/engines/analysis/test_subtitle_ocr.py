"""subtitle_ocr：字幕带定位与字幕条合并（纯函数，OCR 可注入）。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import ModuleType

import pytest

from dramaclip.engines.analysis import subtitle_ocr
from dramaclip.engines.analysis.subtitle_ocr import (
    _Band,
    _frame_texts,
    _merge_runs,
    _pick_band,
)
from dramaclip.infra import compute_budget

_B = _Band(top=0.6, bottom=0.72)


def test_extract_subtitles_forwards_workers_to_frame_pool(monkeypatch, tmp_path) -> None:
    """analysis.ocr_workers 解析值必须到达帧识别池，而不是被 extract 层吞掉。"""
    captured: dict[str, object] = {}

    def _fake_recognize(*_args, **kwargs):
        captured["workers"] = kwargs.get("workers")
        return {}, 0, False

    monkeypatch.setattr(subtitle_ocr, "_recognize_frames", _fake_recognize)
    segments, band, lines = subtitle_ocr.extract_subtitles(
        tmp_path / "ep.mp4",
        tmp_path / "ocr",
        duration_s=12.0,
        band=(0.8, 0.9),  # 给定带位置：跳过探针帧与 ffmpeg
        ocr=lambda _path: [],
        workers=3,
    )
    assert captured["workers"] == 3
    assert band == (0.8, 0.9)
    assert segments == []
    assert lines is None


def test_build_engine_does_not_upscale_narrow_caption_crops(monkeypatch) -> None:
    """字幕条输入已统一为 800 宽；检测预处理不应再按短边放大到 736。"""
    calls: list[dict[str, object]] = []

    class FakeRapidOCR:
        def __init__(self, params: dict[str, object] | None = None) -> None:
            calls.append(params or {})

    module = ModuleType("rapidocr")
    module.RapidOCR = FakeRapidOCR
    monkeypatch.setitem(sys.modules, "rapidocr", module)

    subtitle_ocr._build_engine(False)
    subtitle_ocr._build_engine(True)

    assert calls[0]["Det.limit_type"] == "max"
    assert calls[0]["Det.limit_side_len"] == subtitle_ocr._ROI_WIDTH
    assert "EngineConfig.onnxruntime.use_dml" not in calls[0]
    assert calls[1]["EngineConfig.onnxruntime.use_dml"] is True
    assert calls[1]["Det.limit_type"] == "max"


def _probes_with_banner() -> list[list[tuple[str, float, float, float]]]:
    """4 个探针帧：免责横幅（常驻）+ 逐帧变化的台词字幕（65% 高度）。"""
    probes = []
    for index in range(4):
        probes.append(
            [
                ("剧情纯属虚构", 0.94, 0.98, 0.9),
                (f"第{index}句台词", 0.65, 0.68, 0.95),
            ]
        )
    return probes


def test_pick_band_locates_dialogue_and_skips_banner() -> None:
    band = _pick_band(_probes_with_banner())
    assert band is not None
    assert band.top < 0.7 and band.bottom > 0.64


def test_pick_band_all_persistent_returns_none() -> None:
    probes = [[("纯横幅", 0.94, 0.98, 0.9)] for _ in range(4)]
    assert _pick_band(probes) is None


def test_pick_band_empty_probes_returns_none() -> None:
    assert _pick_band([]) is None


def test_merge_runs_joins_same_text() -> None:
    boxes = lambda t, c: [(t, 0.66, 0.68, c)]  # noqa: E731
    results = [
        (0.0, boxes("你好", 0.9)),
        (1.0, boxes("你好", 0.95)),
        (2.0, boxes("再见", 0.9)),
    ]
    segments = _merge_runs(results)
    assert [s.text for s in segments] == ["你好", "再见"]
    assert segments[0].start == 0.0
    assert segments[0].end == 1.5, "邻条各让到采样中点，不各补各的 1.0s"
    assert abs(segments[0].conf - 0.925) < 1e-6


def test_merge_runs_fuzzy_text_joins() -> None:
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [(0.0, boxes("这是苍南市的冠军")), (1.0, boxes("这是苍南市的冠军了"))]
    segments = _merge_runs(results)
    assert len(segments) == 1
    assert segments[0].text == "这是苍南市的冠军了"


def test_frame_texts_orders_same_line_boxes_left_to_right() -> None:
    boxes = [
        ("浙北大学", 0.71, 0.79, 0.95, 0.52),
        ("爸我考上了", 0.70, 0.79, 0.96, 0.18),
    ]
    [(t0, text, conf)] = _frame_texts([(28.0, boxes)])
    assert t0 == 28.0
    assert text == "爸我考上了浙北大学"
    assert conf == pytest.approx(0.955)


def test_frame_texts_removes_duplicate_char_in_overlapping_boxes() -> None:
    boxes = [
        ("肥了", 0.34, 0.76, 1.0, 0.19, 0.32),
        ("他自", 0.33, 0.76, 1.0, 0.33, 0.46),
        ("自己的腰包", 0.32, 0.78, 0.9, 0.43, 0.72),
    ]
    [(_, text, _conf)] = _frame_texts([(62.75, boxes)])
    assert text == "肥了他自己的腰包"


def test_frame_texts_keeps_repeated_chars_in_adjacent_boxes() -> None:
    boxes = [
        ("自己", 0.34, 0.76, 1.0, 0.20, 0.36),
        ("自己爬上去", 0.33, 0.76, 0.95, 0.37, 0.72),
    ]
    [(_, text, _conf)] = _frame_texts([(80.0, boxes)])
    assert text == "自己自己爬上去"


def test_frame_texts_orders_two_lines_before_inline_x() -> None:
    boxes = [
        ("第二行", 0.78, 0.84, 0.9, 0.2),
        ("上行右块", 0.68, 0.74, 0.9, 0.55),
        ("上行左块", 0.68, 0.74, 0.9, 0.15),
    ]
    [(_, text, _conf)] = _frame_texts([(1.0, boxes)])
    assert text == "上行左块上行右块第二行"


def test_merge_runs_empty_frame_splits_runs() -> None:
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [(0.0, boxes("你好")), (1.0, []), (2.0, boxes("你好"))]
    segments = _merge_runs(results)
    assert len(segments) == 2, "中间无字帧断开运行，不跨帧拼接"


def test_merge_runs_drops_single_char_fragments() -> None:
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [(0.0, boxes("你")), (1.0, boxes("你是谁"))]
    segments = _merge_runs(results)
    assert [s.text for s in segments] == ["你是谁"], "单字残条丢弃，不污染对齐"


# ---- 条驻留区间：标点噪声与补时重叠（2026-10-09 真机 ep1 取证）----
#
# 两条独立的病，同一处修：
# 1) 标点参与相似度判据 → 同一条字幕因描边碎符号裂成两条。真机 42~43s 实测
#    「他的皇节早就包经换了一个人，」/「～，。他的皇节早就已经换了一个人」
#    原文相似度 0.80 < 阈值 0.85 判不延续；去标点后 0.96 判延续。
# 2) 头尾补时（-0.5/+1.0）逐条独立补 → 相邻条必然重叠：台词连着念时条间隔就是
#    采样间隔 1s，而补量合计 1.5s。真机 ep1 28 条里 13 对重叠。修法不是调小常量
#    （拍阈值），是按邻条位置划分间隔——重叠在构造上不可能，空白间隔照旧补满。


def test_merge_runs_punctuation_jitter_joins_and_strips() -> None:
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [
        (42.0, boxes("他的皇节早就包经换了一个人，")),
        (43.0, boxes("～，。他的皇节早就已经换了一个人")),
    ]
    segments = _merge_runs(results)
    assert [s.text for s in segments] == ["他的皇节早就包经换了一个人"], (
        "标点不是台词语义：判延续前先剥，条文本里也不留碎符号"
    )


def test_merge_runs_adjacent_bars_never_overlap() -> None:
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [(float(i), boxes(f"第{i}句台词")) for i in range(4)]
    bars = _merge_runs(results)
    assert len(bars) == 4
    for index in range(len(bars) - 1):
        prev, nxt = bars[index], bars[index + 1]
        assert nxt.start >= prev.end, f"驻留窗重叠：{prev} / {nxt}"
    assert (bars[0].start, bars[0].end) == (0.0, 0.5)
    assert (bars[1].start, bars[1].end) == (0.5, 1.5)
    assert (bars[3].start, bars[3].end) == (2.5, 4.0), "末条无邻条，尾补按消失延迟补满"


def test_merge_runs_keeps_padding_across_blank_frames() -> None:
    """隔了空白帧的邻条不挤窄补时：起止误差兜底要留够，否则擦除窗早关漏擦。"""
    boxes = lambda t: [(t, 0.66, 0.68, 0.9)]  # noqa: E731
    results = [(0.0, boxes("你好")), (1.0, []), (2.0, []), (3.0, boxes("再见"))]
    bars = _merge_runs(results)
    assert [b.text for b in bars] == ["你好", "再见"]
    assert bars[0].end == 1.0, "间隔 3s > 补量：尾补满 1.0s"
    assert bars[1].start == 2.5, "头补 0.5s 是采样间隔的一半，不是邻条边界"


# ── A2：extract_subtitles 回传探测到的字幕带（用完即弃 → 落库避让）────────────
#
# ffmpeg 探针/裁帧不打真帧：monkeypatch 掉 _probe_frames/_iter_sample_frame_chunks，
# 只验「探到的 band 必须跟着 segments 一起回来」这条数据链。

def test_extract_subtitles_cleans_frames_on_ocr_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames_dir = tmp_path / "ocr_frames"
    frames_dir.mkdir()
    (frames_dir / "f0001.jpg").write_bytes(b"frame")
    monkeypatch.setattr(subtitle_ocr, "_probe_frames", lambda *_a, **_k: [])
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_a, **_k: iter([[(0, frames_dir / "f0001.jpg")]]),
    )

    def boom(_path: str) -> list[tuple[str, float, float, float]]:
        raise RuntimeError("OCR 引擎炸了")

    with pytest.raises(RuntimeError, match="OCR 引擎炸了"):
        subtitle_ocr.extract_subtitles(
            Path("fake.mp4"),
            tmp_path,
            duration_s=1.0,
            ocr=boom,
            band=(0.6, 0.72),
        )

    assert not frames_dir.exists()


def test_extract_subtitles_cleans_frames_on_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames_dir = tmp_path / "ocr_frames"
    frames_dir.mkdir()
    frame = frames_dir / "f0001.jpg"
    frame.write_bytes(b"frame")
    cancel = threading.Event()
    monkeypatch.setattr(subtitle_ocr, "_probe_frames", lambda *_a, **_k: [])
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_a, **_k: iter([[(0, frame)]]),
    )

    def cancel_ocr(_path: str) -> list[tuple[str, float, float, float]]:
        cancel.set()
        return [("台词", 0.65, 0.68, 0.9)]

    with pytest.raises(subtitle_ocr.runner.FfmpegError, match="取消"):
        subtitle_ocr.extract_subtitles(
            Path("fake.mp4"),
            tmp_path,
            duration_s=1.0,
            ocr=cancel_ocr,
            band=(0.6, 0.72),
            cancel=cancel,
        )

    assert not frames_dir.exists()


def test_extract_subtitles_honors_frame_and_char_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames_dir = tmp_path / "ocr_frames"
    frames_dir.mkdir()
    frames = []
    for index in range(4):
        frame = frames_dir / f"f{index:04d}.jpg"
        frame.write_bytes(b"frame")
        frames.append((index, frame))
    monkeypatch.setattr(subtitle_ocr, "_probe_frames", lambda *_a, **_k: [])
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_a, **_k: iter([frames]),
    )
    seen: list[str] = []

    def ocr(path: str) -> list[tuple[str, float, float, float]]:
        seen.append(path)
        return [("台词很长", 0.65, 0.68, 0.9)]

    segments, _band, _lines = subtitle_ocr.extract_subtitles(
        Path("fake.mp4"),
        tmp_path,
        duration_s=4.0,
        ocr=ocr,
        band=(0.6, 0.72),
        max_frames=2,
        max_chars=8,
    )

    assert len(seen) == 2
    assert len(segments) == 1
    assert not frames_dir.exists()


def test_char_budget_stops_submitting_new_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames_dir = tmp_path / "ocr_frames"
    frames_dir.mkdir()
    frames = []
    for index in range(20):
        frame = frames_dir / f"f{index:04d}.jpg"
        frame.write_bytes(b"frame")
        frames.append((index, frame))
    monkeypatch.setattr(subtitle_ocr, "_probe_frames", lambda *_a, **_k: [])
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_a, **_k: iter([frames]),
    )
    seen: list[str] = []

    def ocr(path: str) -> list[tuple[str, float, float, float]]:
        seen.append(path)
        return [("台词很长", 0.65, 0.68, 0.9)]

    segments, _band, _lines = subtitle_ocr.extract_subtitles(
        Path("fake.mp4"),
        tmp_path,
        duration_s=20.0,
        ocr=ocr,
        band=(0.6, 0.72),
        max_frames=20,
        max_chars=4,
    )

    assert len(seen) <= compute_budget.ocr_workers()
    assert len(segments) == 1
    assert not frames_dir.exists()


def test_extract_subtitles_returns_detected_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probes = [[(f"第{i}句台词", 0.65, 0.68, 0.95)] for i in range(4)]
    monkeypatch.setattr(
        subtitle_ocr, "_probe_frames", lambda *_a, **_k: [(0.5, p) for p in probes]
    )
    monkeypatch.setattr(
        subtitle_ocr, "_iter_sample_frame_chunks", lambda *_a, **_k: iter([])
    )
    segments, band, lines = subtitle_ocr.extract_subtitles(
        Path("fake.mp4"), tmp_path, duration_s=3.0, ocr=lambda _p: []
    )
    assert segments == []
    assert band is not None, "探测到的字幕带必须回传，不能用完即弃"
    assert band[0] <= 0.65 and band[1] >= 0.68, "回传的 band 覆盖探针实测位置"
    assert lines is not None and lines[0][0] <= 0.65, "行框同样回传（逐行擦除用）"


def test_extract_subtitles_band_none_when_not_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_probe_frames", lambda *_a, **_k: [])
    monkeypatch.setattr(
        subtitle_ocr, "_iter_sample_frame_chunks", lambda *_a, **_k: iter([])
    )
    segments, band, lines = subtitle_ocr.extract_subtitles(
        Path("fake.mp4"), tmp_path, duration_s=3.0, ocr=lambda _p: []
    )
    assert segments == [] and band is None and lines is None, (
        "未探到带 → band/行框均为 None（NULL 语义）"
    )


def test_extract_subtitles_passes_through_given_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden_probe(*_a: object, **_k: object) -> object:
        raise AssertionError("外部已给 band，不应再探")

    monkeypatch.setattr(subtitle_ocr, "_probe_frames", forbidden_probe)
    monkeypatch.setattr(
        subtitle_ocr, "_iter_sample_frame_chunks", lambda *_a, **_k: iter([])
    )
    segments, band, lines = subtitle_ocr.extract_subtitles(
        Path("fake.mp4"), tmp_path, duration_s=3.0, ocr=lambda _p: [], band=(0.5, 0.6)
    )
    assert segments == []
    assert band == (0.5, 0.6), "外部传入的 band 原样回传（调用方拿它落库）"
    assert lines is None, "外部传入 band 时行框未知，回 None（调用方按整带回退）"


# ---- 逐行擦除框：贴字不贴带 + 花字/道具字不进擦除集（2026-10-07 审计） ----


def test_cluster_lines_stroke_margin_not_band_expand() -> None:
    """行框余量是描边级（0.008≈15px），不是整带包络的 0.04（77px）——
    此前逐行框吃 _BAND_EXPAND，矩形比文字高 3 倍，delogo 直接够到嘴。"""
    candidates = [(0.653, 0.696), (0.660, 0.700)]
    lines = subtitle_ocr._cluster_lines(candidates, (0.613, 0.740))
    assert len(lines) == 1
    assert abs(lines[0].top - (0.653 - 0.008)) < 1e-6
    assert abs(lines[0].bottom - (0.700 + 0.008)) < 1e-6


def test_cluster_lines_filters_decorative_text_by_band() -> None:
    """真机 ep9 三脏行：竖排花字人物卡 (0.089,0.263)、道具招幌「芋萬」
    (0.199,0.413) 都是画面真实文字——但不是台词字幕，禁止进擦除集。"""
    candidates = [(0.089, 0.263), (0.199, 0.413), (0.653, 0.696), (0.660, 0.700)]
    lines = subtitle_ocr._cluster_lines(candidates, (0.613, 0.740))
    assert [(round(b.top, 3), round(b.bottom, 3)) for b in lines] == [
        (round(0.653 - 0.008, 3), round(0.700 + 0.008, 3))
    ], "只有台词带内的行能进擦除集"


def test_line_in_dialogue_band_shared_predicate() -> None:
    """共享谓词：export 读取端用它对存量行框再夹一次，两边永不漂移。"""
    f = subtitle_ocr.line_in_dialogue_band
    assert f((0.653, 0.696), (0.613, 0.740)) is True
    assert f((0.089, 0.263), (0.613, 0.740)) is False
    assert f((0.199, 0.413), (0.613, 0.740)) is False


# ---- 台词行形状闸（2026-10-09 业主裁决 B：位置不做判据，形状做判据）----
#
# 「字幕不许落在画面中间」与「字幕精准覆盖原字幕」在源字幕本就烧在中部时互斥。
# 业主选覆盖优先，于是信任判据只剩形状与跨帧强度：一条真台词行的行框高度是
# 有界的（真机 10 集实测 0.094–0.108），而误检聚合（两行 OCR 合并、片头字幕墙、
# 道具字据整页）高度翻倍。位置不是证据——横屏剧把字幕烧在 0.55 也是真字幕。


def test_line_is_caption_row_shape_gate() -> None:
    f = subtitle_ocr.line_is_caption_row
    assert f((0.809, 0.903)) is True  # 第6集真机行框 h=0.094
    assert f((0.798, 0.906)) is True  # 第2集真机行框 h=0.108（十集里最宽的一档）
    assert f((0.619, 0.772)) is False  # 第6集存量脏行 h=0.153，正糊在下半张脸
    assert f((0.840, 0.856)) is False  # 切镜半帧采到的标点残迹


def test_cluster_lines_drops_out_of_shape_rows() -> None:
    """带心在台词带内、但高度不像一行台词（两行 OCR 合并成一条高框）→ 不擦。"""
    candidates = [(0.820, 0.891), (0.620, 0.760)]
    lines = subtitle_ocr._cluster_lines(candidates, (0.600, 0.930))
    assert [(round(b.top, 3), round(b.bottom, 3)) for b in lines] == [(0.812, 0.899)]


# ---- 单帧道具文字幕墙不得定带（2026-10-09 真机 ep6 满屏误擦） ----
#
# 台词字幕是「跨帧持续出现在同一位置」的通道；一帧里密集出现的竖排/整页
# 文字（银票字据、片头字幕墙）只在该帧存在。旧实现按**框数**投票，一帧
# 8 个框盖过 4 帧各 1 个真台词框 → 带定到脸上、擦除糊脸、真台词留在屏上。


def _probes_with_prop_page() -> list[subtitle_ocr.FrameResult]:
    """10 探针帧：4 帧底部台词、其中 1 帧另有整页字据（8 个高框）。"""
    frames: list[subtitle_ocr.FrameResult] = [[] for _ in range(10)]
    for i, index in enumerate((0, 3, 5, 8)):
        frames[index] = [(f"台词{i}", 0.820, 0.891, 0.8)]
    frames[1] = [
        ("此银雨整", 0.413, 0.619, 0.81),
        ("以解燃眉之急", 0.407, 0.693, 0.83),
        ("皇后私扣一半", 0.416, 0.714, 0.72),
        ("国丈自认", 0.437, 0.584, 0.52),
        ("双贵于京城", 0.431, 0.652, 0.60),
        ("皇后變賣首飾", 0.431, 0.732, 0.59),
        ("今有同凭", 0.475, 0.669, 0.52),
        ("家业不无", 0.627, 0.764, 0.55),
    ]
    return frames


def test_pick_band_ignores_single_frame_prop_page() -> None:
    band = _pick_band(_probes_with_prop_page())
    assert band is not None
    assert band.top >= 0.7, f"带被单帧字据定到脸上了：{band}"
    assert band.bottom <= 0.95


def test_prop_page_never_reaches_line_rects() -> None:
    """整条 producer 链：字据框既不进带，也不进行框（否则 delogo 糊脸）。"""
    probes = _probes_with_prop_page()
    candidates = subtitle_ocr._dialogue_candidates(probes)
    band = subtitle_ocr._band_from(candidates)
    assert band is not None
    lines = subtitle_ocr._cluster_lines(candidates, band)
    assert [(round(b.top, 3), round(b.bottom, 3)) for b in lines] == [(0.812, 0.899)]


# ---- 带包络行距吸收（v0.2.5 6.1：2026-11-13 成片体检 112s 残字在带外沿）----


def test_band_from_absorbs_second_row_of_two_line_subtitle() -> None:
    """两行字幕的第二行 top 距中位锚超 ±0.08 窗——包络按行距吸收后带盖住两行。

    吸收半径 = _LINE_PITCH_MAX（一个行距）：行高 0.094–0.108 + 行间的两行字幕，
    第二行不再整行落带外；band 兜底擦（行框缺失回退整带）与压位定位随之覆盖。
    """
    candidates = [(0.72, 0.81), (0.85, 0.93)]
    band = subtitle_ocr._band_from(candidates)
    assert band is not None
    assert band.top <= 0.72, f"第一行落带外：{band}"
    assert band.bottom >= 0.93, f"第二行落带外：{band}"


def test_band_from_does_not_absorb_distant_decor() -> None:
    """隔半个画面的簇不吸附（吸收半径只够一个行距）：带不会被撑到花字/道具上。"""
    candidates = [(0.82, 0.891), (0.40, 0.55)]
    band = subtitle_ocr._band_from(candidates)
    assert band is not None
    assert band.top >= 0.7, f"远簇被吸进带里：{band}"


# ---- OCR 算力档（2026-12-25：auto 优先 DirectML，失败回 CPU）----


class _EmptyOcrOutput:
    txts = None
    boxes = None
    scores = None


class _ScriptedOcrEngine:
    """记录后端与调用次数；raise_on_call 时 DML 调用抛后端错误。"""

    def __init__(self, use_dml: bool, *, raise_on_call: bool = False) -> None:
        self.use_dml = use_dml
        self.raise_on_call = raise_on_call
        self.calls = 0

    def __call__(self, _image_path: str) -> _EmptyOcrOutput:
        self.calls += 1
        if self.raise_on_call and self.use_dml:
            raise RuntimeError("DML run failed")
        return _EmptyOcrOutput()


@pytest.fixture
def _reset_ocr_gpu_globals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subtitle_ocr, "_gpu_disabled_reason", "")
    monkeypatch.setattr(subtitle_ocr, "_LAST_REPORT", None)
    monkeypatch.setattr(subtitle_ocr, "_OCR_REPORT_LOGGED", False)


def _install_factory(
    monkeypatch: pytest.MonkeyPatch,
    engines: list[_ScriptedOcrEngine],
    *,
    dml_init_raises: bool = False,
    dml_call_raises: bool = False,
) -> list[bool]:
    constructed: list[bool] = []

    def _fake_build(use_dml: bool) -> _ScriptedOcrEngine:
        constructed.append(use_dml)
        if use_dml and dml_init_raises:
            raise RuntimeError("DML init failed")
        engine = _ScriptedOcrEngine(use_dml, raise_on_call=dml_call_raises)
        engines.append(engine)
        return engine

    monkeypatch.setattr(subtitle_ocr, "_build_engine", _fake_build)
    return constructed


def _run_once(device: str | None, reports: list[dict]) -> list:
    ocr = subtitle_ocr._rapidocr(device, reports.append)
    return ocr("frame.jpg")


def test_ocr_cpu_intent_never_requests_dml(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engines: list[_ScriptedOcrEngine] = []
    constructed = _install_factory(monkeypatch, engines)
    reports: list[dict] = []

    assert _run_once("cpu", reports) == []

    assert constructed == [False]
    assert engines[0].use_dml is False
    report = reports[-1]
    assert report["component"] == "analysis.ocr"
    assert (report["requested"], report["resolved"], report["actual"]) == (
        "cpu",
        "cpu",
        "cpu",
    )
    assert report["fallback"] is False


def test_ocr_auto_uses_dml_when_available(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engines: list[_ScriptedOcrEngine] = []
    constructed = _install_factory(monkeypatch, engines)
    reports: list[dict] = []

    _run_once("auto", reports)

    assert constructed == [True]
    assert engines[0].use_dml is True
    report = reports[-1]
    assert (report["requested"], report["resolved"], report["actual"]) == (
        "auto",
        "dml",
        "dml",
    )
    assert report["fallback"] is False


def test_ocr_auto_without_dml_ep_reports_plain_cpu(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: False)
    engines: list[_ScriptedOcrEngine] = []
    constructed = _install_factory(monkeypatch, engines)
    reports: list[dict] = []

    _run_once("auto", reports)

    assert constructed == [False]
    report = reports[-1]
    # 根本没有 DML EP 是正常选型到 CPU，不是「试过 GPU 又失败」的 fallback。
    assert (report["resolved"], report["actual"], report["fallback"]) == (
        "cpu",
        "cpu",
        False,
    )
    assert report["reason"]


def test_ocr_dml_init_failure_rebuilds_cpu_and_falls_back(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engines: list[_ScriptedOcrEngine] = []
    constructed = _install_factory(monkeypatch, engines, dml_init_raises=True)
    reports: list[dict] = []

    _run_once("auto", reports)

    assert constructed == [True, False]
    report = reports[-1]
    assert report["requested"] == "auto"
    assert report["resolved"] == "dml"
    assert report["actual"] == "cpu"
    assert report["fallback"] is True
    assert "DML 初始化失败" in report["reason"]
    # 进程级熔断：后续实例不再重复尝试 DML。
    assert subtitle_ocr._gpu_disabled_reason


def test_ocr_dml_runtime_failure_retries_frame_on_cpu(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engines: list[_ScriptedOcrEngine] = []
    constructed = _install_factory(monkeypatch, engines, dml_call_raises=True)
    reports: list[dict] = []

    _run_once("auto", reports)

    assert constructed == [True, False]
    dml_engine, cpu_engine = engines
    assert dml_engine.calls == 1  # 失败的 DML 调用
    assert cpu_engine.calls == 1  # 同一帧用 CPU 重试成功
    report = reports[-1]
    assert report["fallback"] is True
    assert report["actual"] == "cpu"
    assert "DML 推理失败" in report["reason"]


def test_ocr_gpu_failure_circuit_breaker_skips_dml_next_instance(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engines: list[_ScriptedOcrEngine] = []
    _install_factory(monkeypatch, engines, dml_init_raises=True)
    first_reports: list[dict] = []
    _run_once("auto", first_reports)

    # 新一集 = 新的 _RapidOcrCall，但共享进程熔断原因：不再构造 DML。
    second_engines: list[_ScriptedOcrEngine] = []
    second_built = _install_factory(monkeypatch, second_engines)
    second_reports: list[dict] = []
    _run_once("auto", second_reports)

    assert second_built == [False]
    assert second_reports[-1]["fallback"] is True
    assert second_reports[-1]["actual"] == "cpu"


def test_ocr_unknown_device_rejected() -> None:
    with pytest.raises(ValueError):
        subtitle_ocr._rapidocr("tpu")


# ---- 探针帧缩放：全帧 OCR 太贵，探针也走 800 宽 ----


def test_probe_frames_scale_down_to_roi_width(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """探针帧必须缩到 _ROI_WIDTH 宽：1080p 全帧 OCR 0.91s/帧，800 宽 0.40s/帧。

    字幕行坐标是「框 ÷ 图片高」的归一化比例，等比缩放不改比例，带/行框口径不变。
    """
    seen: list[list[str]] = []

    def fake_run(args: list[str], **_kwargs: object) -> None:
        seen.append(list(args))
        Path(args[-1]).write_bytes(b"probe")

    monkeypatch.setattr(subtitle_ocr.runner, "run", fake_run)
    probes = subtitle_ocr._probe_frames(
        Path("fake.mp4"), tmp_path, 10.0, lambda _p: []
    )
    assert len(seen) == subtitle_ocr._PROBE_COUNT
    assert len(probes) == subtitle_ocr._PROBE_COUNT
    for args in seen:
        vf = args[args.index("-vf") + 1]
        assert vf == f"scale={subtitle_ocr._ROI_WIDTH}:-2"


def test_frame_profile_counts_empty_and_stable_frames() -> None:
    from dramaclip.engines.analysis.ocr_profile import build_frame_profile

    profile = build_frame_profile(
        [(0.0, "你好", 0.9), (1.0, "你好", 0.9), (2.0, "", 0.0)],
        similar=lambda a, b: a == b,
    )

    assert profile.frames == 3
    assert profile.text_frames == 2
    assert profile.empty_frames == 1
    assert profile.stable_frames == 1
    assert profile.chars == 4
    assert profile.stable_ratio_all == pytest.approx(1 / 3)
    assert profile.stable_ratio_text == pytest.approx(0.5)


def test_frame_profile_blank_frame_restarts_continuity() -> None:
    from dramaclip.engines.analysis.ocr_profile import build_frame_profile

    profile = build_frame_profile(
        [
            (0.0, "你好", 0.9),
            (1.0, "", 0.0),
            (2.0, "你好", 0.9),
            (3.0, "你好", 0.9),
        ],
        similar=lambda a, b: a == b,
    )

    assert profile.stable_frames == 1


def test_frame_profile_uses_similar_predicate_for_jitter() -> None:
    from dramaclip.engines.analysis.ocr_profile import build_frame_profile

    profile = build_frame_profile(
        [(0.0, "你好世界", 0.9), (1.0, "你好世界啊", 0.9)],
        similar=subtitle_ocr._similar,
    )

    assert profile.stable_frames == 1


def test_frame_profile_empty_input_ratios_are_zero() -> None:
    from dramaclip.engines.analysis.ocr_profile import build_frame_profile

    profile = build_frame_profile([], similar=lambda a, b: False)

    assert profile.frames == 0
    assert profile.text_frames == 0
    assert profile.empty_frames == 0
    assert profile.stable_frames == 0
    assert profile.stable_ratio_all == 0.0
    assert profile.stable_ratio_text == 0.0


def test_extract_subtitles_emits_frame_profile_log(monkeypatch, tmp_path, caplog) -> None:
    def _fake_recognize(*_args, **_kwargs):
        results = {
            0: [("你好", 0.6, 0.7, 0.9)],
            1: [("你好", 0.6, 0.7, 0.9)],
        }
        return results, 4, False

    monkeypatch.setattr(subtitle_ocr, "_recognize_frames", _fake_recognize)
    caplog.set_level("INFO", logger="dramaclip.engines.analysis.subtitle_ocr")

    segments, _band, _lines = subtitle_ocr.extract_subtitles(
        tmp_path / "ep.mp4",
        tmp_path / "ocr",
        duration_s=3.0,
        band=(0.8, 0.9),
        ocr=lambda _path: [],
    )

    assert len(segments) == 1
    assert "OCR 帧画像" in caplog.text
    assert "稳定帧 1" in caplog.text


def test_recognize_frames_logs_stage_timings(monkeypatch, tmp_path, caplog) -> None:
    frame = tmp_path / "f0001.jpg"
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_args, **_kwargs: iter([[(0, frame)]]),
    )
    caplog.set_level("INFO", logger="dramaclip.engines.analysis.subtitle_ocr")

    results, _chars, budget = subtitle_ocr._recognize_frames(
        tmp_path / "ep.mp4",
        tmp_path,
        _B,
        duration_s=2.0,
        ocr=lambda _path: [("你好", 0.6, 0.7, 0.9)],
        max_frames=1,
        max_chars=100,
        cancel=None,
        workers=1,
    )

    assert 0 in results
    assert budget is False
    assert "OCR 耗时" in caplog.text
    assert "推理累计" in caplog.text
    assert "抽帧" in caplog.text


def test_sample_chunks_accumulate_extract_timing(monkeypatch, tmp_path) -> None:
    import time

    from dramaclip.engines.analysis.ocr_profile import OcrStageTimings

    def fake_run(args, **_kwargs) -> None:
        time.sleep(0.03)
        template = Path(args[-1])
        template.parent.mkdir(parents=True, exist_ok=True)
        (template.parent / "f0001.jpg").write_bytes(b"frame")

    monkeypatch.setattr(subtitle_ocr.runner, "run", fake_run)
    timings = OcrStageTimings()

    chunks = list(
        subtitle_ocr._iter_sample_frame_chunks(
            tmp_path / "ep.mp4",
            tmp_path,
            _B,
            duration_s=1.0,
            max_frames=10,
            timings=timings,
        )
    )

    assert len(chunks) == 1
    assert timings.extract_seconds >= 0.01


class _BlockingSpyEngine:
    def __init__(self) -> None:
        self._gate = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = 0

    def __call__(self, _image_path: str) -> object:
        import time

        with self._gate:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.02)
        with self._gate:
            self.active -= 1
        return object()


def test_dml_inference_serialized_under_frame_pool(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engine = _BlockingSpyEngine()
    monkeypatch.setattr(subtitle_ocr, "_build_engine", lambda _use_dml: engine)
    ocr = subtitle_ocr._rapidocr("auto", None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(ocr, [f"f{i}.jpg" for i in range(12)]))

    assert engine.calls == 12
    assert engine.max_active == 1
    assert ocr.infer_seconds >= 0.1


def test_cpu_inference_not_serialized_by_dml_lock(
    monkeypatch: pytest.MonkeyPatch, _reset_ocr_gpu_globals: None
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(subtitle_ocr, "_dml_available", lambda: True)
    engine = _BlockingSpyEngine()
    monkeypatch.setattr(subtitle_ocr, "_build_engine", lambda _use_dml: engine)
    ocr = subtitle_ocr._rapidocr("cpu", None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(ocr, [f"f{i}.jpg" for i in range(12)]))

    assert engine.calls == 12
    assert engine.max_active >= 2


def test_ink_score_separates_strokes_from_flat_and_smooth_background() -> None:
    import numpy as np

    from dramaclip.engines.analysis.ocr_blank import ink_score

    flat = np.full((96, 480), 128, dtype=np.uint8)
    gradient = np.tile(np.linspace(40, 210, 480, dtype=np.uint8), (96, 1)).astype(
        np.uint8
    )
    light_text = flat.copy()
    light_text[30:40, 60:220] = 245
    light_text[44:54, 60:180] = 245
    dark_text = np.full((96, 480), 200, dtype=np.uint8)
    dark_text[30:40, 60:220] = 15
    dark_text[44:54, 60:180] = 15

    assert ink_score(flat) < 0.01
    assert ink_score(gradient) < 0.01
    assert ink_score(light_text) > 0.05
    assert ink_score(dark_text) > 0.05
    assert ink_score(np.zeros((0, 0), dtype=np.uint8)) is None


def test_blank_shadow_strict_threshold_only_counts_lower_empty_frames() -> None:
    from dramaclip.engines.analysis.ocr_blank import BlankShadowStats

    stats = BlankShadowStats()
    for score in (0.001, 0.002, 0.09):
        stats.add(score, has_text=False)
    for score in (0.08, 0.10):
        stats.add(score, has_text=True)

    report = stats.report()
    assert report is not None
    assert report.ocr_empty == 3
    assert report.ocr_text == 2
    assert report.strict_threshold == pytest.approx(0.08)
    # 严格小于阈值：0.001/0.002 可省，0.09 与有字最低分 0.08 都不算。
    assert report.strict_skippable == 2
    assert "未跳过推理" in stats.format_log()


def test_blank_shadow_counts_unreadable_frames_without_threshold() -> None:
    from dramaclip.engines.analysis.ocr_blank import BlankShadowStats

    stats = BlankShadowStats()
    stats.add(None, has_text=False)
    stats.add(0.12, has_text=True)

    report = stats.report()
    assert report is not None
    assert report.scored == 1
    assert report.unscored == 1
    assert "评分失败 1" in stats.format_log()


def test_recognize_frames_shadow_reports_but_never_skips_ocr(
    monkeypatch, tmp_path, caplog
) -> None:
    frame0 = tmp_path / "f0000.jpg"
    frame1 = tmp_path / "f0001.jpg"
    monkeypatch.setattr(
        subtitle_ocr,
        "_iter_sample_frame_chunks",
        lambda *_args, **_kwargs: iter([[(0, frame0), (1, frame1)]]),
    )
    # 即使像素信号极低（未来可能被判空），shadow 阶段也必须照常调用 OCR。
    monkeypatch.setattr(subtitle_ocr, "read_ink_score", lambda _path: 0.001)

    ocr_calls: list[str] = []

    def _fake_ocr(path: str):
        ocr_calls.append(path)
        if "f0000" in path:
            return [("你好", 0.6, 0.7, 0.9)]
        return []

    caplog.set_level("INFO", logger="dramaclip.engines.analysis.subtitle_ocr")

    results, chars, budget = subtitle_ocr._recognize_frames(
        tmp_path / "ep.mp4",
        tmp_path,
        _B,
        duration_s=2.0,
        ocr=_fake_ocr,
        max_frames=2,
        max_chars=100,
        cancel=None,
        workers=1,
    )

    assert budget is False
    assert chars == 2
    assert len(ocr_calls) == 2
    assert set(results) == {0, 1}
    assert "空白门控 shadow" in caplog.text
    assert "未跳过推理" in caplog.text
