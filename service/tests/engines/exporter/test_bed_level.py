"""压底分档：段里有台词就抬原声，没有就让路。

回归动机（2026-12-08 业主裁决）：原声比例不给用户下拉，改成按段自动判——「这一段有没有人
在说话」是唯一判据。四条边界锁在这里：旁白段不受影响、有台词抬到 25%、只有一声「嗯」不抬、
拿不到语音区回退现状 8%。另锁两件容易被"顺手简化"掉的事：抬了原声必须进段签名（否则旧音频
被当新档复用），以及抬音量不许把侧链丢掉（那才真会糊）。
"""

from __future__ import annotations

import random
from pathlib import Path
from types import SimpleNamespace

from dramaclip.engines.analysis.models import SpeechZone
from dramaclip.engines.exporter import bed_level, segment_cache, segment_command
from dramaclip.engines.narration.models import TimelineSegment


def _zones(*spans: tuple[float, float]) -> list[SpeechZone]:
    return [SpeechZone(start=a, end=b) for a, b in spans]


def test_narration_keeps_its_own_level_even_with_dialogue() -> None:
    """旁白段旁白是主体，台词在底下只是环境声——这句不许被"有台词"改写。"""
    assert bed_level.bed_volume(
        "narration", zones=_zones((0.0, 5.0)), start=0.0, end=5.0
    ) == bed_level._NARRATION_BED_VOLUME


def test_ducked_segment_with_dialogue_gets_raised() -> None:
    assert bed_level.bed_volume(
        "ducked", zones=_zones((12.0, 14.5)), start=11.0, end=16.0
    ) == bed_level._DIALOGUE_BED_VOLUME


def test_ducked_segment_without_dialogue_stays_low() -> None:
    assert bed_level.bed_volume(
        "ducked", zones=_zones((0.0, 1.0)), start=11.0, end=16.0
    ) == bed_level._DUCKED_BED_VOLUME


def test_no_zones_falls_back_to_current_level() -> None:
    """该集没分析 / 旧库无 audio_features：不猜，等于现状。"""
    assert bed_level.bed_volume(
        "ducked", zones=None, start=0.0, end=6.0
    ) == bed_level._DUCKED_BED_VOLUME


def test_short_burst_is_not_counted_as_dialogue() -> None:
    """一声「嗯」把整段抬到 25%，只是把底噪和音乐一起放大。"""
    assert bed_level.bed_volume(
        "ducked", zones=_zones((2.0, 2.3)), start=0.0, end=5.0
    ) == bed_level._DUCKED_BED_VOLUME


def test_dialogue_seconds_only_counts_overlap() -> None:
    total = bed_level.dialogue_seconds(_zones((0.0, 1.0), (3.0, 6.0)), 2.0, 4.0)
    assert total == 1.0


def test_overlapping_asr_sentences_are_merged_not_summed() -> None:
    """ASR 句子互相重叠很常见（一集可重叠到 2 倍集长），逐条相加会让阈值形同虚设。"""
    total = bed_level.dialogue_seconds(_zones((0.0, 2.0), (1.0, 3.0), (2.0, 2.5)), 0.0, 5.0)
    assert total == 3.0


def test_modes_with_original_windows_do_not_lift() -> None:
    """对谈/独白：剧在原声窗里已经按原音量放过，旁白窗再抬只会跟主持人抢。"""
    assert bed_level.bed_volume(
        "ducked", zones=_zones((12.0, 14.5)), start=11.0, end=16.0, lift=False
    ) == bed_level._DUCKED_BED_VOLUME


def test_key_dialogue_segment_gets_key_level() -> None:
    """全片解说关键台词段：覆盖关键窗且有台词 → 抬到关键档 38%。"""
    assert bed_level.bed_volume(
        "ducked", zones=_zones((12.0, 14.5)), start=11.0, end=16.0, key_dialogue=True
    ) == bed_level._KEY_DIALOGUE_BED_VOLUME
    assert bed_level._KEY_DIALOGUE_BED_VOLUME == "0.38"


def test_key_dialogue_without_dialogue_stays_low() -> None:
    """关键窗标了但窗口里没台词（布局挪窗）→ 仍是 8%，不凭空抬原声。"""
    assert bed_level.bed_volume(
        "ducked", zones=_zones((0.0, 1.0)), start=11.0, end=16.0, key_dialogue=True
    ) == bed_level._DUCKED_BED_VOLUME


def test_cut_command_honours_explicit_bed_volume() -> None:
    args = segment_command.cut_segment_args(
        "src.mp4", "out.mp4", start=0.0, end=3.0, audio="ducked",
        tts_audio="tts.mp3", rng=random.Random(0),
        bed_volume=bed_level._DIALOGUE_BED_VOLUME,
    )
    graph = args[args.index("-filter_complex") + 1]
    assert "volume=0.3," in graph
    assert segment_command._SIDECHAIN_COMPRESS in graph, "抬了原声更不能丢侧链，否则旁白开口就糊"
    assert graph.index("sidechaincompress") < graph.index("amix")


def test_cut_command_full_narration_uses_ratio_four() -> None:
    """全片解说侧链比 4；默认仍是 6（其它模式对拍不变）。"""
    args = segment_command.cut_segment_args(
        "src.mp4", "out.mp4", start=0.0, end=3.0, audio="ducked",
        tts_audio="tts.mp3", rng=random.Random(0),
        bed_volume=bed_level._KEY_DIALOGUE_BED_VOLUME,
        sidechain_ratio=segment_command._FULL_NARRATION_SIDECHAIN_RATIO,
    )
    graph = args[args.index("-filter_complex") + 1]
    assert "sidechaincompress=threshold=0.05:ratio=4:attack=20:release=250" in graph
    assert "ratio=6" not in graph


def test_full_narration_sidechain_ratio_enters_segment_signature(tmp_path: Path) -> None:
    """全片解说段签名带 sidechain_ratio=4（旧 ratio=6 段重渲）；其它模式不记。"""
    from dramaclip.engines.narration.models import PlanData

    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    segment = TimelineSegment(episode_id="ep1", start=0.0, end=4.0, audio="ducked")
    full_plan = PlanData(mode="full_narration", timeline=[segment])
    raw_plan = PlanData(mode="raw_clip", timeline=[segment])
    for plan, expected in ((full_plan, 4), (raw_plan, None)):
        config = SimpleNamespace(
            plan=plan, jitter_enabled=False, out_size=(1080, 1920), label_spec=None,
            drama_spec=None, voice_chain=True, x264_preset="medium",
        )
        inputs = segment_cache._declared_inputs(
            config, segment, str(source), [], "tts.mp3", "none",
            (0.0, 0.0, 0.0, 0.0), "0.08",
        )
        assert inputs.get("sidechain_ratio") == expected


def _declared(segment: TimelineSegment, tmp_path: Path) -> dict[str, object]:
    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    config = SimpleNamespace(
        jitter_enabled=False,
        out_size=(1080, 1920),
        label_spec=None,
        drama_spec=None,
        voice_chain=True,
        x264_preset="medium",
    )
    return segment_cache._declared_inputs(
        config, segment, str(source), [], "tts.mp3", "none", (0.0, 0.0, 0.0, 0.0), "0.25"
    )


def test_raised_bed_volume_enters_segment_signature(tmp_path: Path) -> None:
    segment = TimelineSegment(episode_id="ep1", start=0.0, end=4.0, audio="ducked")
    assert _declared(segment, tmp_path)["bed_volume"] == "0.25"


def test_legacy_level_keeps_old_signature_shape(tmp_path: Path) -> None:
    """等于旧口径的段不记这个键：否则一次升级让全库段缓存失效、整片重渲。"""
    segment = TimelineSegment(episode_id="ep1", start=0.0, end=4.0, audio="ducked")
    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    config = SimpleNamespace(
        jitter_enabled=False, out_size=(1080, 1920), label_spec=None, drama_spec=None,
        voice_chain=True, x264_preset="medium",
    )
    inputs = segment_cache._declared_inputs(
        config, segment, str(source), [], "tts.mp3", "none", (0.0, 0.0, 0.0, 0.0), "0.08"
    )
    assert "bed_volume" not in inputs
