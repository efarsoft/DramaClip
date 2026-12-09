"""真机模式门禁压底判据（立案④声学道）的预测模型：段级天花板必须算进去。

2026-10-24 真机跑 indextts2 的 `full_narration`，这条判据报 −4.62 dB 超容差红，但压底是
照声明做事的：段级 `alimiter` 先把出厂就热的干音整体削掉 3.2–3.6 dB，而旧预测拿的是**没
过限幅**的干音响度。本文件把「引擎电平比天花板响」这一档钉成 CI 用例——门禁不许在换响引擎
时假红，也不许为了绿灯放宽容差。

变异锚点：把预测改回 `power_sum_db(dry_lufs, bed_lufs + bed_gain)`（漏掉限幅级），
`test_hot_dry_audio_passes_the_duck_gate` 必红；把探针滤镜手抄成字面量，
`test_limiter_probe_reuses_production_filter_builders` 必红；让探针量不到时悄悄退回旧模型，
`test_unmeasured_limiter_probe_is_a_failure_not_a_fallback` 必红。
"""

from __future__ import annotations

import importlib.util
import math
import random
import subprocess  # noqa: S404 - 参数为受控列表
import sys
from pathlib import Path
from typing import Any

import pytest

_REPO = Path(__file__).resolve().parents[3]
_GATE_SCRIPT = _REPO / "scripts" / "verify_modes.py"


def _load_mode_gate():
    spec = importlib.util.spec_from_file_location("verify_modes", _GATE_SCRIPT)
    assert spec is not None and spec.loader is not None
    gate = importlib.util.module_from_spec(spec)
    sys.modules["verify_modes"] = gate
    # verify_modes 在 import 时永久替换 encoder.cut_segment_args 为捕获包装，
    # exec 后必须还原——否则同进程后续测试内省该签名看到的是 (*args, **kw)
    # （test_drama_name_layer 会假红；同款还原见 test_w1_gates._load_mode_gate）。
    from dramaclip.engines.exporter import encoder

    original = encoder.cut_segment_args
    try:
        spec.loader.exec_module(gate)
    finally:
        encoder.cut_segment_args = original
    return gate


def _bed_gain_db(declared: str) -> float:
    return 20.0 * math.log10(float(declared))


def test_declared_chain_probe_rebuilds_the_whole_audio_path() -> None:
    """预测值不是一个加法式，而是「按声明把整条音频链重跑一遍」量出来的那个数。

    两件事必须同时成立：`volume` / `atempo` 只从生产自己的 `filter_complex` 里读（探针
    要是自己另写一份声明值，就跟生产失联了），而 `aformat` / 侧链 / `amix=normalize=0` /
    天花板逐字复用 encoder 的构造（手抄一份只能证明门禁跟自己一致）。

    为什么不许退回加法式：干音过天花板 + 原声按 20lg v 功率相加，漏掉的两级都随床的档位
    变——侧链的压深随床有多响而变，`amix` 之后的天花板在床抬响以后给整段多削一档。8% 时
    两级合计 0.2 dB（所以旧式看着一直对），25% 时实测残差 −3.4 dB，足够把每一段有台词的
    段判成「压底没生效」。
    """
    from dramaclip.engines.exporter import encoder

    gate = _load_mode_gate()
    graph = (
        "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.25,atempo=1.04[bg];"
        "[1:a]aformat=sample_rates=48000:channel_layouts=stereo,atempo=1.04,"
        "asplit=2[tts][sc0];"
        # 侧链补静音这一级必须照抄生产：sidechaincompress 按侧链收尾，旁白比画面短
        # 就会把床一起截短（2026-12-09 尾巴无声）。段长 (6.5-0.5)/1.04 = 5.769s。
        "[sc0]apad=whole_dur=5.769[sc];"
        f"[bg][sc]{encoder._SIDECHAIN_COMPRESS}[bed];"
        "[bed][tts]amix=inputs=2:duration=first:normalize=0,"
        f"{encoder._peak_ceiling_filter()},ebur128=framelog=quiet[a]"
    )
    seen: list[list[str]] = []

    def fake_sh(args: list[str]) -> Any:
        seen.append(args)
        return type("P", (), {"stderr": "  I:         -18.1 LUFS  Threshold", "returncode": 0})()

    original = gate.sh
    gate.sh = fake_sh
    try:
        got = gate._declared_mix_lufs(
            Path("ep1.mp4"), Path("dry.wav"),
            start=0.5, end=6.5, volume="0.25",
            filter_complex="[0:a]volume=0.25,atempo=1.04[bg]",
        )
    finally:
        gate.sh = original

    assert got == pytest.approx(-18.1)
    assert seen and seen[0][seen[0].index("-filter_complex") + 1] == graph
    assert gate._atempo_of("[0:a]volume=0.25,atempo=1.04[bg]") == "1.04"
    assert gate._atempo_of("[0:a]volume=0.25[bg]") is None


def test_limiter_probe_reuses_production_filter_builders() -> None:
    """探针那一遍必须逐字复用生产构造（格式统一 + 真峰天花板），不许在门禁里抄第二份。

    抄来的数只能证明门禁跟自己一致，证明不了它量的是生产那条链——而 `alimiter` 的参数
    （limit / level=disabled / latency=true）任何一个不同都会削出不同的量。两条断言各管一头：
    相等式管"值现在对不对"，字面量缺席管"值是从哪来的"。
    """
    from dramaclip.engines.exporter import encoder

    gate = _load_mode_gate()
    assert gate._limiter_probe_filters() == (
        f"{encoder._audio_format_filter()},{encoder._peak_ceiling_filter()}"
    )
    assert "alimiter=limit=" not in _GATE_SCRIPT.read_text(encoding="utf-8"), (
        "门禁脚本里出现了手抄的天花板滤镜"
    )


def _record(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    """一条混音段的插桩记录：三个文件都要真的存在（`_check_ducking` 认「文件在不在」）。"""
    base: dict[str, Any] = {
        "audio": "narration",
        "has_tts_input": True,
        "mixed": True,
        "filter_complex": f"volume={_NARRATION_BED}",
        "out_path": str(tmp_path / "seg.mp4"),
        "tts_path": str(tmp_path / "dry.wav"),
        "source": str(tmp_path / "ep1.mp4"),
        "start": 0.0,
        "end": 6.0,
    }
    base.update(kw)
    for key in ("out_path", "tts_path", "source"):
        Path(str(base[key])).write_bytes(b"x")
    return base


def _patch_readings(
    monkeypatch: pytest.MonkeyPatch, gate, readings: dict[str, tuple[float | None, float | None]],
    probe: tuple[float | None, float | None], bed_lufs: float | None,
    declared_mix: float | None = -17.07,
) -> list[str]:
    """把三处读数换成假值：段/干音响度、干音天花板探针、源窗口，外加声明链探针的返回。

    探针遍收到的滤镜串（真不真复用生产构造）由上一条用例管；这里只喂数。
    """
    seen: list[str] = []

    def fake_ebur128(path: Path, pre_filters: str = "") -> tuple[float | None, float | None]:
        if pre_filters:
            seen.append(pre_filters)
            return probe
        return readings[str(path)]

    monkeypatch.setattr(gate, "ebur128", fake_ebur128)
    monkeypatch.setattr(gate, "source_window_lufs", lambda *a: bed_lufs)
    monkeypatch.setattr(gate, "_declared_mix_lufs", lambda *a, **k: declared_mix)
    return seen


_NARRATION_BED = "0.1"


def test_unmeasured_limiter_probe_is_a_failure_not_a_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """探针量不到 = 判红，不许退回「没过限幅的干音」那套旧算式。

    退回旧模型就是把这次的真红写成"环境没量到"蒙过去——业主立案④要的恰恰是这一列可信。
    """
    gate = _load_mode_gate()
    seg, dry = tmp_path / "seg.mp4", tmp_path / "dry.wav"
    readings = {str(seg): (-17.2, -8.1), str(dry): (-13.6, 0.7)}
    seen = _patch_readings(monkeypatch, gate, readings, (None, None), -12.4)

    failures, stats = gate._check_ducking("full_narration", [_record(tmp_path)])

    assert seen, "压底判据没跑限幅探针遍"
    assert "压底残差" not in "".join(failures)
    assert any("限幅" in f for f in failures), failures
    assert stats["duck_measured"] == 0


def test_measured_limiter_cut_lands_in_the_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """削底量要上账：残差归零之后，「引擎出厂电平变响」这件事只剩这一列看得见。

    #36（indextts2 干音超 0 dBFS）不能被这次修法藏起来，所以每一段的削底幅度进
    summary.json，并由基线漂移跟踪。
    """
    gate = _load_mode_gate()
    seg, dry = tmp_path / "seg.mp4", tmp_path / "dry.wav"
    readings = {str(seg): (-17.2, -8.1), str(dry): (-13.6, 0.7)}
    _patch_readings(monkeypatch, gate, readings, (-17.2, -7.9), -12.4)

    failures, stats = gate._check_ducking("full_narration", [_record(tmp_path)])

    assert failures == [], failures
    assert stats["duck_residuals"] == [pytest.approx(-0.13, abs=0.01)]
    assert stats["duck_limiter_cuts"] == [pytest.approx(-3.6, abs=0.02)]
    assert stats["duck_worst_limiter_db"] == pytest.approx(-3.6, abs=0.02)
    # 只落 summary.json 还不够：残差修好后它恒等于零，「引擎出厂电平变响」只剩这一列能报漂移
    assert "duck_worst_limiter_db" in gate._BASELINE_FLOAT_METRICS


def _ffmpeg() -> str:
    from dramaclip.infra.ffmpeg.binaries import resolve_ffmpeg

    return resolve_ffmpeg()


def _sh(args: list[str]) -> None:
    proc = subprocess.run(  # noqa: S603
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-800:]


@pytest.fixture(scope="module")
def hot_voice_over_bed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """一条**真的会吃到段级限幅**的段：热干音（真峰 ≈0 dBFS）+ 已压底的原声源。

    干音用四个正弦相加（与 `test_mix` 的确定性原声床同法）而不是单支正弦：单支正弦的
    峰均比只有 3 dB，量不出"响引擎"的真实形状；四支叠加峰均比 ≈6 dB，落进 indextts2
    干音那一档（实测 LUFS −13.6 / 真峰 +0.7）。夹具自己先量一遍，干音没过 −2.5 dB 削底
    就直接红——素材悄悄变均匀的话，下面那条用例就成了量空气。
    """
    d = tmp_path_factory.mktemp("duck-limiter")
    src = d / "ep1.mp4"
    dry = d / "dry.wav"
    _sh([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=8",
         "-f", "lavfi", "-i",
         "aevalsrc=0.30*sin(2*PI*97*t)+0.26*sin(2*PI*613*t)"
         "+0.22*sin(2*PI*2371*t)+0.18*sin(2*PI*5903*t)"
         "|0.30*sin(2*PI*101*t)+0.26*sin(2*PI*617*t)"
         "+0.22*sin(2*PI*2377*t)+0.18*sin(2*PI*5909*t):s=48000:d=8",
         "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-shortest", str(src)])
    # 旁白形态照真机：mono 24 kHz（`test_mix` 的 `stereo_source_and_mono_tts` 同法）
    _sh([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i",
         "aevalsrc=0.34*sin(2*PI*113*t)+0.30*sin(2*PI*701*t)"
         "+0.22*sin(2*PI*1801*t)+0.14*sin(2*PI*4201*t):s=24000:d=6",
         "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(dry)])
    return src, dry


def test_hot_dry_audio_passes_the_duck_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hot_voice_over_bed: tuple[Path, Path]
) -> None:
    """真渲染 + 真量法：引擎再响也不许让压底判据假红（这条在旧模型下必红）。

    用生产 `cut_segment_args` 出段、用门禁自己的三条量法读数，所以它测的是判据模型本身，
    不是某个假想的滤镜串。
    """
    from dramaclip.engines.exporter import encoder

    gate = _load_mode_gate()
    monkeypatch.setattr(gate, "FFMPEG", _ffmpeg())
    src, dry = hot_voice_over_bed
    out = tmp_path / "seg.mp4"

    gate.CAPTURED.clear()
    args = gate._capturing_cut_args(
        str(src), str(out), start=0.5, end=6.0, audio="narration",
        tts_audio=str(dry), rng=random.Random(0),
    )
    record = gate.CAPTURED[-1]
    _sh([_ffmpeg(), *args])

    dry_lufs, dry_peak = gate.ebur128(dry)
    limited_lufs, _ = gate.ebur128(dry, pre_filters=gate._limiter_probe_filters())
    assert dry_lufs is not None and limited_lufs is not None
    assert limited_lufs - dry_lufs < -2.5, (
        f"这段干音只被天花板削掉 {limited_lufs - dry_lufs:.2f} dB，没进「响引擎」区间，"
        f"用例在量空气（干音 {dry_lufs} LUFS / 真峰 {dry_peak} dBTP）"
    )

    failures, stats = gate._check_ducking("full_narration", [record])
    assert failures == [], failures
    assert stats["duck_measured"] == 1
    assert abs(stats["duck_max_residual_db"]) <= gate.DUCK_RESIDUAL_TOL_DB

    # 旧模型（干音不过限幅）在同一段上会给出多大残差：把它算出来，证明这条用例真的
    # 覆盖了 2026-10-24 那形状，而不是恰好两段都绿
    voiced, _ = gate.ebur128(out)
    bed = gate.source_window_lufs(src, 0.5, 6.0)
    old_predicted = gate.power_sum_db(dry_lufs, bed + _bed_gain_db(encoder._NARRATION_BED_VOLUME))
    assert voiced - old_predicted < -gate.DUCK_RESIDUAL_TOL_DB, (
        f"旧模型残差只有 {voiced - old_predicted:.2f} dB，本用例拦不住漏算限幅级的回归"
    )


def _film_with_map(tmp_path: Path, *, windows: list[tuple[int, float]], total: float) -> Path:
    """造一支成片占位 + 它的 `.filmmap.json`（只有 `seq` / `film_start` 两列被门禁消费）。"""
    film = tmp_path / "film.mp4"
    film.write_bytes(b"x")
    rows = [{"seq": seq, "film_start": start} for seq, start in windows]
    (tmp_path / "film.filmmap.json").write_text(
        __import__("json").dumps(rows), encoding="utf-8"
    )
    return film


def test_duck_refuses_to_measure_from_the_normalized_film(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """段文件不在就直接判红并说明原因，不许拿成片窗口凑数。

    2026-12-09 试过「按 filmmap 在成片上量窗口」，8 段残差齐刷刷 +3.0 dB：成片已经过
    Phase C 的整片 loudnorm（这一晚抬了约 3 dB），而声明链探针量的是归一之前的电平——
    差一个整片增益就全成了假红。判据只能量段产物，所以门禁默认保留段文件。
    """
    gate = _load_mode_gate()
    dry = tmp_path / "dry.wav"
    dry.write_bytes(b"x")
    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    seg = tmp_path / "seg_003.mp4"
    record = _record(tmp_path, out_path=str(seg))
    seg.unlink()
    film = _film_with_map(tmp_path, windows=[(2, 0.0), (3, 6.0), (4, 12.0)], total=18.0)
    monkeypatch.setattr(gate, "probe_duration_s", lambda *_a, **_k: 18.0)

    failures, stats = gate._check_ducking("full_narration", [record], film)

    assert any("Phase C" in f for f in failures), failures
    assert stats["duck_measured"] == 0


def test_duration_tolerance_models_the_per_segment_mux_slack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """8 段那 0.21s 是每段一帧的拼接零头，不是丢了/多了段——容差必须随段数增长。

    真机 2026-12-09：Σ段产物 119.994s = 规划 119.99s，成片 120.203s，逐段多 0.008–0.058s。
    旧容差 0.10 判红；按 `基础 + 每段` 建模后同一支片子是绿的，而真丢一整段（≥2s）照样红。
    """
    gate = _load_mode_gate()
    captured = []
    for index, seconds in enumerate([20.981, 16.650, 13.842, 15.850,
                                     13.710, 11.869, 14.242, 12.850]):
        seg = tmp_path / f"seg_{index:03d}.mp4"
        _write_sig(seg, seconds)
        captured.append({"out_path": str(seg)})
    film = _film_with_map(
        tmp_path,
        windows=[(i, s) for i, s in enumerate([0.0, 20.989, 37.677, 51.538,
                                               67.426, 81.148, 93.037, 107.292])],
        total=120.203,
    )
    monkeypatch.setattr(gate, "probe_duration_s", lambda *_a, **_k: 120.203)

    failures, stats = gate._check_duration_reconciliation(
        "full_narration", captured, 120.203, film
    )

    assert failures == [], failures
    assert stats["duration_vs_planned_s"] == pytest.approx(0.21, abs=0.01)
    assert stats["duration_tolerance_s"] == pytest.approx(0.58, abs=0.01)
    assert stats["segments_in_film"] == 8

    # 同一支片子真丢一段（少 12s）必须红，容差按段数放大不许把丢段吃掉
    failures, _ = gate._check_duration_reconciliation(
        "full_narration", captured[:7], 108.2, film
    )
    assert failures, "少一整段却判绿——容差建模放过头了"


def test_filmmap_segment_count_mismatch_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成片里有 9 段、生产只记了 8 段 = 有段被拼进来没走记账（残留 seg_*.mp4）。"""
    gate = _load_mode_gate()
    captured = []
    for index in range(8):
        seg = tmp_path / f"seg_{index:03d}.mp4"
        _write_sig(seg, 10.0)
        captured.append({"out_path": str(seg)})
    film = _film_with_map(
        tmp_path, windows=[(i, i * 10.0) for i in range(9)], total=90.0
    )
    monkeypatch.setattr(gate, "probe_duration_s", lambda *_a, **_k: 90.0)

    failures, stats = gate._check_duration_reconciliation(
        "full_narration", captured, 90.0, film
    )

    assert any("有段被拼了进来" in f for f in failures), failures
    assert stats["segments_in_film"] == 9


def _write_sig(seg: Path, seconds: float) -> None:
    """按生产签名格式落一个 sidecar（段文件不存在，门禁必须从签名读时长）。"""
    import json

    from dramaclip.engines.exporter.signatures import _SIG_VERSION, _sig_path_for

    seg.parent.mkdir(parents=True, exist_ok=True)
    _sig_path_for(seg).write_text(
        json.dumps({"version": _SIG_VERSION, "recorded": {"duration_s": seconds}}),
        encoding="utf-8",
    )
