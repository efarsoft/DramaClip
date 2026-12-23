"""A-M3 验收（0.2.8 导入与 QC）：查重、同名不覆盖、硬限与软限分开。

守方案 §4.3 的三条与 §8 的两条：

1. 同内容摘要 → 复用老卡，库里只有一张（同一段录音导两次不该出现两张卡，各自被
   不同项目引用着，之后就不知道哪张才是「那个声音」）。
2. 同名不同内容 → 新 id + 「（导入）」后缀；老卡的名字与被引用的那一条不动。
3. >8MB 直接拒（ValueError → RPC -32326），不截断。
4. QC 四类坏样本（太短 / 纯静音 / 爆音 / 双人）都建卡但 `usable=false`，且写明原因；
   `single_speaker` 量得到时给布尔，量不到是 `None`（没测就说没测）。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dramaclip.api import voice as voice_api
from dramaclip.flows import voice_library
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

_SR = 22050


def _speech_like(path: Path, *, seconds: float = 5.0, amplitude: float = 0.3) -> Path:
    """带停顿与极低噪底的「像人声」样本（同 test_voice_library 的造数口径）。"""
    import soundfile as sf

    t = np.arange(int(_SR * seconds)) / _SR
    gate = (np.sin(2 * np.pi * 2.5 * t) > -0.2).astype("float32")
    tone = amplitude * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 7 * t))
    rng = np.random.default_rng(7)
    signal = tone * gate + rng.normal(0, 1e-4, t.size)
    sf.write(str(path), signal.astype("float32"), _SR)
    return path


def _silence(path: Path, *, seconds: float = 5.0) -> Path:
    import soundfile as sf

    sf.write(str(path), np.zeros(int(_SR * seconds), dtype="float32"), _SR)
    return path


def _clipped(path: Path, *, seconds: float = 5.0) -> Path:
    """爆音：一半样本贴顶（clip_ratio≈0.5，远过 0.5% 的门槛）。"""
    import soundfile as sf

    t = np.arange(int(_SR * seconds)) / _SR
    signal = np.sign(np.sin(2 * np.pi * 220 * t)).astype("float32") * 0.999
    sf.write(str(path), signal, _SR)
    return path


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    logs: list[str] = []
    yield SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(lambda event: logs.append(str(event.get("message") or event))),
        data_dir=tmp_path / "data",
        logs=logs,
    )


def _import(
    ctx: SimpleNamespace, path: Path, *, name: str = "我的声音", speakers: int | None = None
) -> dict:
    return voice_library.import_reference(
        ctx,
        name=name,
        source_file=path,
        engine="audiocpp",
        speaker_probe=lambda _p: speakers,
    )


def test_import_creates_card_with_qc(ctx: SimpleNamespace, tmp_path: Path) -> None:
    result = _import(ctx, _speech_like(tmp_path / "seed.wav"), speakers=1)
    profile = result["profile"]
    assert result["reused"] is False
    assert profile["qc"]["usable"] is True
    assert profile["qc"]["single_speaker"] is True
    assert profile["kind"] == "reference" and profile["source"] == "upload"
    seed = Path(ctx.data_dir) / "voices" / profile["id"] / "seed.wav"
    assert seed.is_file(), "导入必须落自己的一份 seed，不能引用用户的源文件"
    assert profile["fingerprint"] == voice_library.fingerprint_of(seed)


def test_import_reference_always_targets_local_clone_engine(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    result = voice_library.import_reference(
        ctx,
        name="误从 Edge 导入",
        source_file=_speech_like(tmp_path / "seed.wav"),
        engine="edge",
        speaker_probe=lambda _p: 1,
    )
    assert result["profile"]["engine"] == "audiocpp"


def test_same_content_imports_once(ctx: SimpleNamespace, tmp_path: Path) -> None:
    source = _speech_like(tmp_path / "seed.wav")
    first = _import(ctx, source, name="温润男声", speakers=1)
    second = _import(ctx, source, name="另一个名字", speakers=1)
    assert second["reused"] is True
    assert second["profile"]["id"] == first["profile"]["id"]
    assert second["profile"]["name"] == "温润男声", "复用的是老卡，名字不许被后来的导入改掉"
    assert len(profiles_repo.list_all(ctx.conn)) == 1
    assert any("已在库里" in line for line in ctx.logs)


def test_same_name_different_content_gets_suffix(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    first = _import(
        ctx, _speech_like(tmp_path / "a.wav", amplitude=0.3), name="我的声音", speakers=1
    )
    second = _import(
        ctx, _speech_like(tmp_path / "b.wav", amplitude=0.45), name="我的声音", speakers=1
    )
    assert second["reused"] is False
    assert second["profile"]["id"] != first["profile"]["id"]
    assert second["profile"]["name"] == f"我的声音{voice_library.IMPORT_SUFFIX}"
    assert first["profile"]["name"] == "我的声音", "老卡一个字都不许动"
    assert len(profiles_repo.list_all(ctx.conn)) == 2


def test_archived_card_is_not_revived_by_reimport(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    source = _speech_like(tmp_path / "seed.wav")
    first = _import(ctx, source, speakers=1)
    profiles_repo.archive(ctx.conn, str(first["profile"]["id"]))
    again = _import(ctx, source, speakers=1)
    assert again["reused"] is False, "归档过的卡不该因为重新导入而自己回来"
    assert again["profile"]["id"] != first["profile"]["id"]


def test_oversize_file_is_rejected_not_truncated(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    big = tmp_path / "big.wav"
    big.write_bytes(b"\0" * (voice_library.MAX_IMPORT_BYTES + 1))
    with pytest.raises(ValueError, match="8MB"):
        _import(ctx, big)
    assert profiles_repo.list_all(ctx.conn) == [], "被拒的导入不许留下半张卡"


def test_missing_file_is_rejected(ctx: SimpleNamespace, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="找不到参考音频"):
        _import(ctx, tmp_path / "nope.wav")


def test_short_clip_is_created_but_unusable(ctx: SimpleNamespace, tmp_path: Path) -> None:
    """2 秒残音：卡要建（用户能看到「为什么不能用」），但 usable=false。"""
    result = _import(ctx, _speech_like(tmp_path / "tiny.wav", seconds=2.0), speakers=1)
    qc = result["profile"]["qc"]
    assert result["reused"] is False
    assert qc["usable"] is False
    assert "太短" in qc["reason"]
    assert "质检没过" in result["message"]


def test_silence_is_unusable(ctx: SimpleNamespace, tmp_path: Path) -> None:
    qc = _import(ctx, _silence(tmp_path / "silence.wav"), speakers=1)["profile"]["qc"]
    assert qc["usable"] is False
    assert "静音" in qc["reason"]


def test_clipped_is_unusable(ctx: SimpleNamespace, tmp_path: Path) -> None:
    qc = _import(ctx, _clipped(tmp_path / "clip.wav"), speakers=1)["profile"]["qc"]
    assert qc["usable"] is False
    assert "爆音" in qc["reason"]


def test_two_speakers_is_unusable_and_named(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    qc = _import(ctx, _speech_like(tmp_path / "two.wav"), speakers=2)["profile"]["qc"]
    assert qc["single_speaker"] is False
    assert qc["usable"] is False
    assert "2 个人在说话" in qc["reason"]


def test_speaker_probe_unavailable_leaves_it_none(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    """量不到说话人数（云端 ASR / 未装分离模型）：写 None，不冒充单人、也不因此判不过。"""
    qc = _import(ctx, _speech_like(tmp_path / "seed.wav"), speakers=None)["profile"]["qc"]
    assert qc["single_speaker"] is None
    assert qc["usable"] is True


def test_measure_speakers_without_runtime_is_none(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    assert voice_library.measure_speakers(ctx, _speech_like(tmp_path / "seed.wav")) is None


def test_measure_speakers_counts_distinct_labels(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    """量到了就按标签计数：一条有标签、一条空标签（旁白/噪声不算人）。"""
    segments = [
        SimpleNamespace(speaker="角色A"),
        SimpleNamespace(speaker="角色A"),
        SimpleNamespace(speaker="角色B"),
        SimpleNamespace(speaker=None),
    ]
    ctx.analysis_runtime = SimpleNamespace(
        transcriber=lambda: SimpleNamespace(transcribe=lambda _p, _l: segments)
    )
    assert voice_library.measure_speakers(ctx, _speech_like(tmp_path / "s.wav")) == 2


def test_measure_speakers_swallows_transcriber_errors(
    ctx: SimpleNamespace, tmp_path: Path
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("模型没下载")

    ctx.analysis_runtime = SimpleNamespace(
        transcriber=lambda: SimpleNamespace(transcribe=boom)
    )
    assert voice_library.measure_speakers(ctx, _speech_like(tmp_path / "s.wav")) is None
    assert any("说话人数未测" in line for line in ctx.logs)


def test_rpc_rejects_missing_engine(ctx: SimpleNamespace, tmp_path: Path) -> None:
    with pytest.raises(RpcDomainError) as info:
        voice_api.import_reference(ctx, {"path": str(_speech_like(tmp_path / "s.wav"))})
    assert info.value.code == voice_api._ERR_VOICE_INVALID


def test_rpc_translates_value_error(ctx: SimpleNamespace, tmp_path: Path) -> None:
    big = tmp_path / "big.wav"
    big.write_bytes(b"\0" * (voice_library.MAX_IMPORT_BYTES + 1))
    with pytest.raises(RpcDomainError) as info:
        voice_api.import_reference(ctx, {"path": str(big), "engine": "audiocpp"})
    assert info.value.code == voice_api._ERR_VOICE_INVALID
    assert "8MB" in str(info.value)
