"""段太粗时的「借句界重切」：切点必须落在字与字之间，一个字不丢。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.analysis.asr import paraformer
from dramaclip.engines.analysis.models import AsrSegment, WordSpan


def _segment(start: float, text: str, step: float = 0.3) -> AsrSegment:
    words: list[WordSpan] = []
    cursor = start
    for char in text:
        words.append(WordSpan(start=round(cursor, 3), end=round(cursor + step, 3), word=char))
        cursor += step
    return AsrSegment(start=words[0].start, end=words[-1].end, text=text, words=words)


def test_resegment_splits_between_chars_even_with_asr_mismatch() -> None:
    text = "你不等鸡蛋了不等了你自己吃吧一个鸡蛋磨叽二十分钟"
    segment = _segment(0.0, text)
    bounds = [
        (0.0, 1.8, "你不等鸡蛋了。"),
        (1.8, 4.2, "不等了你自己吃吧"),  # whisper 把「磨叽」听成「馍鸡」也要能对上
        (4.2, 9.0, "一个鸡蛋馍鸡二十分钟"),
    ]
    out = paraformer._resegment_by_bounds([segment], bounds)
    assert [seg.text for seg in out] == [
        "你不等鸡蛋了",
        "不等了你自己吃吧",
        "一个鸡蛋磨叽二十分钟",
    ]


def test_resegment_keeps_every_char() -> None:
    text = "妈妈我妈妈干嘛呢你回来了"
    segment = _segment(0.0, text)
    bounds = [(0.0, 1.0, "妈妈我"), (1.0, 2.0, "妈妈"), (2.0, 3.0, "干嘛呢你回来了")]
    out = paraformer._resegment_by_bounds([segment], bounds)
    assert "".join(seg.text for seg in out) == text
    for seg in out:
        assert seg.start < seg.end


def test_resegment_skipped_when_segments_already_fine(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise AssertionError("段落已经够细时不该去借 whisper 句界")

    monkeypatch.setattr(paraformer, "_whisper_bounds", boom)
    # 每段 4 个字：远低于「每段 15 字」的粗段线
    segments = [_segment(float(index), "一二三四") for index in range(8)]
    assert paraformer._resegment_short(segments, Path("x.wav"), None) is None


def test_resegment_skipped_for_long_compilations(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise AssertionError("长合集不该去借 whisper 句界")

    monkeypatch.setattr(paraformer, "_whisper_bounds", boom)
    # 每段 20 字（够粗），但整条跨 200 秒：长合集段数本来就多，不花这份时间
    segments = [
        _segment(float(index) * 100, "你不等鸡蛋了不等了你自己吃吧一")
        for index in range(3)
    ]
    assert paraformer._resegment_short(segments, Path("x.wav"), None) is None


def test_resegment_rejected_when_gain_is_small(monkeypatch) -> None:
    monkeypatch.setattr(
        paraformer,
        "_whisper_bounds",
        lambda *_args, **_kwargs: [(0.0, 1.0, "你不等"), (1.0, 2.0, "鸡蛋了"),
                                   (2.0, 3.0, "不等了"), (3.0, 4.0, "你自己吃")],
    )
    segments = [
        _segment(float(index), "你不等鸡蛋了不等了你自己吃吧一个鸡蛋磨叽")
        for index in range(4)
    ]
    # 4 段切出 4 段＝没有更细，不动下游
    assert paraformer._resegment_short(segments, Path("x.wav"), None) is None


def test_whisper_snapshot_needs_a_models_root(tmp_path: Path) -> None:
    assert paraformer._whisper_snapshot(None) is None
    assert paraformer._whisper_snapshot(tmp_path) is None


def test_whisper_snapshot_prefers_medium(tmp_path: Path) -> None:
    root = tmp_path / "asr" / "faster-whisper"
    for name in ("models--Systran--faster-whisper-base", "models--Systran--faster-whisper-medium"):
        snapshot = root / name / "snapshots" / "abc"
        snapshot.mkdir(parents=True)
        (snapshot / "model.bin").write_bytes(b"")
    picked = paraformer._whisper_snapshot(tmp_path)
    assert picked is not None and "medium" in str(picked)
