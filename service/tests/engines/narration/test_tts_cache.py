"""A5：内容寻址合成缓存（tts_dir/cache/）——key=sha256(text|engine|voice|speed)。

与既有「目标 wav 已存在即跳过」共存：目标命中仍走老判据；目标不在而缓存命中时
copy 落位、不再调引擎（VoiceStudio/autoclip 纪律：改一句只重合成一段）。
容量治理 best-effort：超上限按 mtime 淘汰最旧，任何失败都不许 raise。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import pipeline
from dramaclip.engines.narration import synthesis as synthesis
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)
from dramaclip.engines.tts import cache_identity
from tests.tts_stub import CUES_SUFFIX, write_audio

_DURATION_S = 1.25
_SOURCE = {"ep1": 120.0}


class _CountingTts:
    def __init__(self, name: str = "edge") -> None:
        self.name = name
        self.calls: list[tuple[str, Any]] = []

    def synthesize(self, text: str, voice: Any, out_path: Path) -> Path:
        self.calls.append((text, voice))
        write_audio(out_path, text.encode("utf-8"))  # 与真引擎同契约：连词界边车一起落
        return out_path


def _plan(*texts: str) -> PlanData:
    items = [NarrationText(id=f"n{i}", text=text) for i, text in enumerate(texts)]
    timeline = [
        TimelineSegment(
            episode_id="ep1",
            start=i * 10.0,
            end=i * 10.0 + 8.0,
            audio="narration",
            narration_id=f"n{i}",
        )
        for i in range(len(texts))
    ]
    return PlanData(mode="full_narration", timeline=timeline, narration_texts=items)


def _stub(monkeypatch: pytest.MonkeyPatch, engine: Any) -> None:
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: engine)
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: _DURATION_S)


def _run(
    plan: PlanData,
    tts_dir: Path,
    settings: dict[str, str] | None = None,
) -> PlanData:
    return pipeline.synthesize_narration_texts(
        plan,
        dict(settings or {"tts.engine": "edge"}),
        tts_dir,
        source_durations=_SOURCE,
    )


def _cache_files(tts_dir: Path) -> list[Path]:
    cache = tts_dir / "cache"
    return sorted(p for p in cache.rglob("*") if p.is_file()) if cache.exists() else []


def _audio_entries(tts_dir: Path) -> list[Path]:
    """缓存里的音频条目：词界边车跟着自己的音频进缓存，不算单独一条。"""
    return [p for p in _cache_files(tts_dir) if not p.name.endswith(CUES_SUFFIX)]


def test_cache_hit_restores_target_without_resynthesising(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """目标文件被清掉（换工作目录/清理产物）后，缓存命中不再调引擎。"""
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"

    first = _run(_plan("同一句话"), tts_dir)
    assert len(engine.calls) == 1
    assert len(_audio_entries(tts_dir)) == 1, "合成成功后必须写缓存"
    assert len(_cache_files(tts_dir)) == 2, "词界边车要跟着音频一起进缓存"

    # 模拟产物目录被清（缓存目录保留）
    for item in first.narration_texts:
        assert item.audio_path is not None
        Path(item.audio_path).unlink()

    second = _run(_plan("同一句话"), tts_dir)
    assert len(engine.calls) == 1, "缓存命中不该再调引擎"
    audio = second.narration_texts[0]
    assert audio.audio_path is not None
    landed = Path(str(audio.audio_path))
    assert landed.read_text(encoding="utf-8") == "同一句话"
    assert landed.with_name(f"{landed.stem}{CUES_SUFFIX}").is_file(), (
        "缓存里的词界边车要一起落位：它决定解说字幕走不走真实词时"
    )


def test_cache_survives_across_work_dirs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """缓存目录整体搬到新 tts_dir（真实形态：同 data 下多项目共享缓存）。"""
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    dir_a = tmp_path / "a" / "tts"
    _run(_plan("共享文案"), dir_a)
    assert len(engine.calls) == 1

    dir_b = tmp_path / "b" / "tts"
    dir_b.mkdir(parents=True)
    import shutil

    shutil.copytree(dir_a / "cache", dir_b / "cache")
    _run(_plan("共享文案"), dir_b)
    assert len(engine.calls) == 1, "跨目录缓存必须命中"


@pytest.mark.parametrize(
    ("mutate", "settings_b"),
    [
        ("text", {"tts.engine": "edge", "tts.voice": "甲"}),
        ("voice", {"tts.engine": "edge", "tts.voice": "乙"}),
        ("speed", {"tts.engine": "edge", "tts.voice": "甲", "tts.speed": "1.3"}),
    ],
    ids=["text", "voice", "speed"],
)
def test_any_param_change_is_a_cache_miss(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mutate: str,
    settings_b: dict[str, str],
) -> None:
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    _run(_plan("原文案"), tts_dir, {"tts.engine": "edge", "tts.voice": "甲"})
    assert len(engine.calls) == 1

    plan = _plan("改后文案") if mutate == "text" else _plan("原文案")
    _run(plan, tts_dir, settings_b)
    assert len(engine.calls) == 2, f"{mutate} 变了必须缓存不命中、重新合成"


def test_cache_key_is_sha256_of_all_params(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """key 组成的可执行定义：sha256(text|engine|voice|speed) 十六进制即缓存文件名主干。"""
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    _run(
        _plan("文案"),
        tts_dir,
        {"tts.engine": "edge", "tts.voice": "甲", "tts.speed": "1.1"},
    )
    expected = cache_identity.narration_cache_key("文案", "edge", "甲", "1.1")
    names = [p.name for p in _cache_files(tts_dir)]
    assert names == [f"{expected}{CUES_SUFFIX}", f"{expected}.mp3"], (
        f"缓存文件名必须是全参数 sha256（词界边车同名加后缀），实得 {names}"
    )


def test_cache_key_local_identity_is_byte_stable() -> None:
    """P2-6 不变量①：本地引擎（无 api_key/model）缓存键与身份字段无关。

    身份字段缺省为空时前驱不加尾段。**落盘格式版本是另一回事**：2026-12-10 把配音
    统一成 96kbps mp3（此前 32kbps / PCM 冒充 .mp3），旧键下永远是旧音质，所以
    `fmt=` 段恒定存在——这条钉的是「身份不改键」，不是「键千年不动」。"""
    assert synthesis._cache_key("文案", "edge", "甲", "1.1") == synthesis._cache_key(
        "文案", "edge", "甲", "1.1", ""
    )
    assert (
        synthesis._cache_key("文案", "edge", "甲", "1.1")
        == cache_identity.narration_cache_key("文案", "edge", "甲", "1.1")
    )


def test_engine_identity_is_cloud_service_boundary() -> None:
    """云端身份不可逆：换账号/密钥/模型/端点/设备任一变，缓存即换命名空间。"""
    assert synthesis._engine_identity("", "") == ""
    assert synthesis._engine_identity("  ", "  ", device="auto") == ""
    first = synthesis._engine_identity("sk-abc", "cosyvoice-v2")
    assert len(first) == 64 and "sk-abc" not in first
    assert synthesis._engine_identity("", "cosyvoice-v2") != first
    assert synthesis._engine_identity("sk-abc", "m", "https://a/v1") != synthesis._engine_identity(
        "sk-abc", "m", "https://b/v1"
    )
    cpu_identity = synthesis._engine_identity("sk-abc", "cosyvoice-v2", device="cpu")
    cuda_identity = synthesis._engine_identity("sk-abc", "cosyvoice-v2", device="cuda")
    assert cpu_identity != cuda_identity
    assert (
        synthesis._cache_key("t", "edge", "v", "s", first)
        != synthesis._cache_key("t", "edge", "v", "s")
    )


def test_cloud_key_rotation_is_cache_miss(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P2-6 行为：云端密钥轮换 = 换服务，同文同音色不得复用旧音频，必须重合成。"""
    engine = _CountingTts(name="cosyvoice_cloud")
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    base = {
        "tts.engine": "cosyvoice_cloud",
        "tts.voice": "甲",
        "tts.api_key": "sk-old",
        "tts.model": "cosyvoice-v2",
    }
    _run(_plan("同一文案"), tts_dir, base)
    assert len(engine.calls) == 1
    # 先验证「不换 key 的重复调用」仍命中缓存（不重合成）
    _run(_plan("同一文案"), tts_dir, base)
    assert len(engine.calls) == 1, "同服务同参数必须命中缓存"
    base["tts.api_key"] = "sk-new"  # 轮换密钥 = 换服务
    _run(_plan("同一文案"), tts_dir, base)
    assert len(engine.calls) == 2, "换云端密钥必须缓存不命中、重新合成"


@pytest.mark.parametrize(
    ("field", "value"),
    [("tts.model", "cosyvoice-v3"), ("tts.base_url", "https://b/v1"), ("tts.device", "cpu")],
)
def test_cloud_identity_changes_are_cache_miss(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, field: str, value: str
) -> None:
    """模型、兼容端点、显式设备任一变，旧音频都不得冒充新服务结果。"""
    engine = _CountingTts(name="cosyvoice_cloud")
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    settings = {
        "tts.engine": "cosyvoice_cloud",
        "tts.voice": "甲",
        "tts.api_key": "sk-secret",
        "tts.model": "cosyvoice-v2",
        "tts.base_url": "https://a/v1",
        "tts.device": "auto",
    }
    _run(_plan("同一文案"), tts_dir, settings)
    assert len(engine.calls) == 1
    settings[field] = value
    _run(_plan("同一文案"), tts_dir, settings)
    assert len(engine.calls) == 2, f"{field} 变了必须缓存不命中"


def test_sensitive_identity_never_enters_filenames_or_logs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "sk-super-secret"
    engine = _CountingTts(name="cosyvoice_cloud")
    _stub(monkeypatch, engine)
    with caplog.at_level("INFO"):
        _run(
            _plan("同一文案"),
            tmp_path / "tts",
            {"tts.engine": "cosyvoice_cloud", "tts.api_key": secret, "tts.model": "m"},
        )
    names = "|".join(path.name for path in _cache_files(tmp_path / "tts"))
    assert secret not in names
    assert secret not in caplog.text


def test_failed_synthesis_writes_no_cache_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _Broken:
        def synthesize(self, text: str, voice: Any, out_path: Path) -> Path:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"half")
            raise RuntimeError("断线")

    _stub(monkeypatch, _Broken())
    tts_dir = tmp_path / "tts"
    with pytest.raises(RuntimeError, match="合成失败"):
        _run(_plan("失败文案"), tts_dir)
    assert _cache_files(tts_dir) == [], "失败产物绝不能进缓存"


def test_eviction_shrinks_cache_to_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """超上限按 mtime 淘汰最旧：治理后总大小必须回到上限内，且保留的是最新的。"""
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    # 每条缓存 = 音频 ~63B（UTF-8）+ 词界边车 2B；上限 150B → 只容得下最新 2 条
    monkeypatch.setattr(pipeline, "_CACHE_MAX_BYTES", 150)

    texts = [f"第{i}段" + "垫" * 18 for i in range(4)]
    import time

    for text in texts:
        _run(_plan(text), tts_dir)
        time.sleep(0.02)  # 拉开 mtime，让「淘汰最旧」可判定

    files = _cache_files(tts_dir)
    total = sum(p.stat().st_size for p in files)
    assert total <= 150, f"淘汰后缓存总大小 {total} 仍超上限"
    newest = cache_identity.narration_cache_key(texts[-1], "edge", "", "")
    assert any(p.stem == newest for p in files), "最新写入的缓存条目必须保留"


def test_cloud_artifact_written_at_a_sibling_path_still_lands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """云端引擎拿 .mp3 却落一个 .wav 并**返回那条**（dashscope 的形态）：只认临时名，
    每段配音都会在写缓存那一步扑空——出片必败，还在产物目录留下一堆孤儿。
    """

    class _SuffixSwap:
        name = "cosyvoice_cloud"

        def synthesize(self, text: str, voice: Any, out_path: Path) -> Path:
            produced = out_path.with_suffix(".wav")
            produced.parent.mkdir(parents=True, exist_ok=True)
            produced.write_bytes(text.encode("utf-8"))
            return produced

    _stub(monkeypatch, _SuffixSwap())
    tts_dir = tmp_path / "tts"

    plan = _run(_plan("云端一段"), tts_dir, {"tts.engine": "cosyvoice_cloud"})

    audio = plan.narration_texts[0]
    assert audio.audio_path is not None
    assert Path(audio.audio_path).read_text(encoding="utf-8") == "云端一段"
    assert len(_cache_files(tts_dir)) == 1, "引擎返回的产物必须进缓存"
    assert [p for p in tts_dir.iterdir() if p.is_file()] == [Path(audio.audio_path)], (
        "产物目录只留正主：临时名与引擎那条都不能剩成孤儿"
    )


def test_eviction_failures_never_raise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """淘汰 best-effort：缓存文件删不掉（被占用/只读）也不许把合成拖下水。"""
    engine = _CountingTts()
    _stub(monkeypatch, engine)
    tts_dir = tmp_path / "tts"
    _run(_plan("先占一条"), tts_dir)
    victim = _cache_files(tts_dir)[0]

    monkeypatch.setattr(pipeline, "_CACHE_MAX_BYTES", 1)  # 逼出淘汰动作

    def _deny_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == victim:
            raise PermissionError("文件被占用")

    monkeypatch.setattr(Path, "unlink", _deny_unlink)

    result = _run(_plan("再合成一条"), tts_dir)  # 不许抛
    assert result.narration_texts[0].audio_path is not None
