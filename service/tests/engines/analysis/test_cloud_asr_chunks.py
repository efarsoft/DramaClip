"""云端 ASR 多片并发：HTTP 调用可重叠，时间戳/speaker 必须按片起点归并分配。

关键回归：并发完成顺序不固定，而 speaker 标签按出场顺序累计；若在 worker 完成
回调里直接分配角色，最早片（最慢返回）会被编成后出现的角色，编号随调度抖动。
这些用例不发真实网络，_call 全部替身。
"""

from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

import pytest

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr.cloud import (
    DashscopeCloudAsrEngine,
    duration_chunks,
)
from dramaclip.engines.analysis.diarize import _speaker_label


def _write_wav(path: Path, seconds: float = 0.1, rate: int = 16000) -> None:
    frame_count = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frame_count)


def _sentence(text: str, speaker_id: int) -> dict:
    return {
        "begin_time": 0,
        "end_time": 500,
        "text": text,
        "words": [
            {
                "text": text,
                "speaker_id": speaker_id,
                "begin_time": 0,
                "end_time": 500,
            }
        ],
    }


def _install_clips(monkeypatch: pytest.MonkeyPatch, starts: list[float]) -> None:
    clips = [pause_split.Clip(start, start + 10.0) for start in starts]
    monkeypatch.setattr(
        DashscopeCloudAsrEngine, "_chunks", lambda self, wav_path: clips
    )

    def fake_split(wav_path: Path, chunks: list, work_dir: Path):
        return [
            (clip, work_dir / f"clip-{index:02d}.wav")
            for index, clip in enumerate(chunks)
        ]

    monkeypatch.setattr(pause_split, "split_wav", fake_split)


def _clip_index(clip_path: Path) -> int:
    digits = "".join(ch for ch in clip_path.stem if ch.isdigit())
    return int(digits)


def test_chunks_run_concurrently_but_speakers_follow_start_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    starts = [0.0, 10.0, 20.0]
    _install_clips(monkeypatch, starts)

    engine = DashscopeCloudAsrEngine(api_key="sk-test")
    # 片 0 原始 speaker 0、片 1 原始 speaker 1、片 2 又回到 0（跨片编号不保证对齐，
    # 但同一轮内必须按片时间序注册，结果才确定）。
    speaker_by_chunk = {0: 0, 1: 1, 2: 0}
    lock = threading.Lock()
    active = 0
    peak = 0

    def fake_call(clip_path: Path, *, sample_rate: int, clip_seconds: float, **_kw: object):
        nonlocal active, peak
        index = _clip_index(clip_path)
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if index == 0:
                # 最早的片最慢返回：制造完成顺序 1,2,0，诱惑实现按完成序分配标签。
                time.sleep(0.15)
            return [_sentence(f"台词{index}", speaker_by_chunk[index])]
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(engine, "_call", fake_call)

    segments = engine.transcribe(wav)

    assert peak >= 2, "多片应当并发请求以重叠网络等待"
    assert [round(s.start) for s in segments] == starts
    assert [s.text for s in segments] == ["台词0", "台词1", "台词2"]
    # 时间序注册：id0→角色A、id1→角色B、片2 的 id0 复用角色A。
    assert [s.speaker for s in segments] == [
        _speaker_label(0),
        _speaker_label(1),
        _speaker_label(0),
    ]


def test_single_chunk_does_not_open_pool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    _install_clips(monkeypatch, [0.0])
    engine = DashscopeCloudAsrEngine(api_key="sk-test")

    lock = threading.Lock()
    active = 0
    peak = 0

    def fake_call(clip_path: Path, *, sample_rate: int, clip_seconds: float, **_kw: object):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            assert sample_rate == 16000
        try:
            return [_sentence("一句", 0)]
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(engine, "_call", fake_call)
    segments = engine.transcribe(wav)

    assert peak == 1
    assert len(segments) == 1
    assert segments[0].speaker == _speaker_label(0)


def test_diarized_short_audio_uses_one_full_clip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """分离模式不能按短句停顿切碎：每片独立分离会把不同说话人都编号成 0。"""
    wav = tmp_path / "ep.wav"
    _write_wav(wav, seconds=0.1)

    def fail_if_pause_split(*_args, **_kwargs):
        raise AssertionError("开启说话人分离时，短音频应整段请求，不做停顿切分")

    monkeypatch.setattr(pause_split, "speech_clips", fail_if_pause_split)

    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=True)
    chunks = engine._chunks(wav)

    assert len(chunks) == 1
    assert chunks[0].start == 0.0
    assert round(chunks[0].end, 3) == 0.1


def test_duration_chunks_are_contiguous_and_bounded() -> None:
    assert duration_chunks(101.0, 240.0) == [pause_split.Clip(0.0, 101.0)]

    chunks = duration_chunks(500.0, 240.0)

    assert len(chunks) == 3
    assert chunks[0].start == 0.0
    assert chunks[-1].end == 500.0
    assert all(
        right.start == left.end for left, right in zip(chunks, chunks[1:], strict=False)
    )
    assert all(clip.end - clip.start <= 240.0 for clip in chunks)


def test_diarized_transcribe_preserves_native_speaker_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav, seconds=0.1)
    engine = DashscopeCloudAsrEngine(api_key="sk-test", diarization=True)

    def fake_split(_wav_path: Path, chunks: list[pause_split.Clip], _work_dir: Path):
        return [(clip, tmp_path / f"clip-{index}.wav") for index, clip in enumerate(chunks)]

    call_count = 0

    def fake_call(_clip_path: Path, *, sample_rate: int, clip_seconds: float, **_kw: object):
        nonlocal call_count
        call_count += 1
        return [
            _sentence("经理质问", 0),
            _sentence("工人申辩", 1),
            _sentence("配角插话", 2),
            _sentence("路人劝阻", 3),
        ]

    monkeypatch.setattr(pause_split, "split_wav", fake_split)
    monkeypatch.setattr(engine, "_call", fake_call)

    segments = engine.transcribe(wav)

    assert call_count == 1
    assert [segment.speaker for segment in segments] == [
        _speaker_label(0),
        _speaker_label(1),
        _speaker_label(2),
        _speaker_label(3),
    ]


def test_chunk_failure_propagates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav = tmp_path / "ep.wav"
    _write_wav(wav)
    _install_clips(monkeypatch, [0.0, 10.0, 20.0])
    engine = DashscopeCloudAsrEngine(api_key="sk-test")

    def fake_call(clip_path: Path, *, sample_rate: int, clip_seconds: float, **_kw: object):
        if _clip_index(clip_path) == 1:
            raise RuntimeError("云端转写失败（限流）")
        return [_sentence("ok", 0)]

    monkeypatch.setattr(engine, "_call", fake_call)

    with pytest.raises(RuntimeError, match="限流"):
        engine.transcribe(wav)
