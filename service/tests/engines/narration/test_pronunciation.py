"""读音词典：项目设置解析、长词优先/不递归替换，以及合成入口与缓存键接线。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.engines.narration import synthesis
from dramaclip.engines.narration.pronunciation import (
    MAX_TERM_CHARS,
    MAX_TERMS,
    PRONUNCIATION_KEY,
    apply_pronunciation,
    lexicon_from_settings,
    parse_pronunciation,
)


class _RecordingEngine:
    name = "audiocpp"

    def __init__(self) -> None:
        self.texts: list[str] = []

    def synthesize(self, text: str, _voice: str, out: Path) -> Path:
        self.texts.append(text)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF")
        return out


def _pool(
    tmp_path: Path, lexicon: dict[str, str]
) -> tuple[synthesis._EnginePool, _RecordingEngine]:
    pool = synthesis._EnginePool(
        "audiocpp", tmp_path / "models", None, pronunciation=lexicon
    )
    engine = _RecordingEngine()
    pool._instances = {"audiocpp": engine}  # noqa: SLF001 - 测试注入，绕开真模型
    return pool, engine


def test_parse_accepts_dict_and_json_and_ignores_dirty_entries() -> None:
    assert parse_pronunciation({}) == {}
    assert parse_pronunciation("") == {}
    assert parse_pronunciation("not-json") == {}
    assert parse_pronunciation(["a"]) == {}
    raw = '{" 重案 ": " 众案 ", "同音": "同音", "": "空", "无读法": " "}'
    assert parse_pronunciation(raw) == {"重案": "众案"}


def test_parse_caps_terms_and_lengths() -> None:
    long_term = "长" * (MAX_TERM_CHARS + 1)
    assert parse_pronunciation({long_term: "读法"}) == {}
    many = {f"词{i}": f"读{i}" for i in range(MAX_TERMS + 20)}
    assert len(parse_pronunciation(many)) == MAX_TERMS


def test_lexicon_from_settings_reads_project_key() -> None:
    settings = {PRONUNCIATION_KEY: '{"行长": "航长"}'}
    assert lexicon_from_settings(settings) == {"行长": "航长"}
    assert lexicon_from_settings({}) == {}
    assert lexicon_from_settings(None) == {}


def test_apply_is_longest_first_and_non_recursive() -> None:
    lexicon = {"长": "常", "长安": "长按", "行长": "航长"}
    assert apply_pronunciation("行长在长安", lexicon) == "航长在长按"

    chain = {"甲": "乙", "乙": "丙"}
    assert apply_pronunciation("甲乙", chain) == "乙丙"
    assert apply_pronunciation("原样", {}) == "原样"


def test_synthesize_item_applies_lexicon_after_flatten_and_keys_cache_on_reading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        synthesis.level_fix,
        "normalize_dry_level",
        lambda _p: SimpleNamespace(log_line=lambda: "ok", measured=True, note=""),
    )
    work_dir, cache_dir = tmp_path / "work", tmp_path / "cache"

    pool, engine = _pool(tmp_path, {"重案": "众案"})
    target = pool.synthesize_item(
        "s1", "他说：「重案组来了」", "", "", work_dir, cache_dir, normalize_level=False
    )
    assert engine.texts == ["他说，众案组来了"]

    plain, plain_engine = _pool(tmp_path, {})
    same = plain.synthesize_item(
        "s1", "他说，众案组来了", "", "", work_dir, cache_dir, normalize_level=False
    )
    assert same == target, "词典替换后的文本就是缓存键文本：同音同址直接复用"
    assert plain_engine.texts == []
    assert "重案组" not in target.name


def test_synthesize_item_without_lexicon_keeps_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        synthesis.level_fix,
        "normalize_dry_level",
        lambda _p: SimpleNamespace(log_line=lambda: "ok", measured=True, note=""),
    )
    pool, engine = _pool(tmp_path, {})
    pool.synthesize_item(
        "s1", "行长来了", "", "", tmp_path / "w", tmp_path / "c", normalize_level=False
    )
    assert engine.texts == ["行长来了"]
