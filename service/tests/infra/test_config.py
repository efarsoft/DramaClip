"""infra.config：默认值合并与类型读取。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dramaclip.infra import config, secrets
from dramaclip.infra.storage.repos import engine_configs as engine_configs_repo


def test_load_persists_defaults_and_merges(memory_db: sqlite3.Connection) -> None:
    settings_repo_set_stub(memory_db)  # 预置一个用户覆盖
    settings = config.load(memory_db)
    assert settings["analysis.full_threshold"] == "15"
    assert settings["llm.model"] == "custom-model"  # 用户覆盖优先
    stored = dict(memory_db.execute("SELECT key, value FROM settings").fetchall())
    assert len(stored) == len(config.DEFAULTS)  # 缺省键已全量落库


def settings_repo_set_stub(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES ('llm.model', 'custom-model', 0)"
    )
    conn.commit()


def test_get_int_fallback_on_invalid(memory_db: sqlite3.Connection) -> None:
    config.load(memory_db)
    settings = dict(memory_db.execute("SELECT key, value FROM settings").fetchall())
    settings["hardware.max_parallel_jobs"] = "oops"
    assert config.get_int(settings, "hardware.max_parallel_jobs") == 2  # 回退默认
    assert config.get_int(settings, "analysis.full_threshold") == 15


def test_get_float_falls_back_to_defaults_on_dirty_value() -> None:
    key = "export.loudness_target_lufs"
    assert config.get_float({key: "-12"}, key) == -12.0  # 用户覆盖优先
    assert config.get_float({key: "abc"}, key) == -14.0  # 脏值回退 DEFAULTS
    assert config.get_float({}, key) == -14.0  # 缺键回退 DEFAULTS
    assert config.get_float({}, "export.loudness_true_peak_dbtp") == -1.5


def test_get_float_raises_for_key_outside_defaults() -> None:
    """`get_float` 比 `get_int` 严：DEFAULTS 里没有的键直接 KeyError，不回 0.0。

    这是有意的分歧，不是待统一的疏漏。响度目标写错一个键名时，静默给 0.0 会把整片推到
    0 LUFS（还顺带炸真峰值门限），比当场报错难查得多。别为了"两个 getter 长得不一样"
    就把它改成 `DEFAULTS.get(key, "0")`。
    """
    with pytest.raises(KeyError):
        config.get_float({}, "export.loudness_typo")


def test_load_overlays_enabled_engine_secret_without_settings_copy(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    secrets.attach(memory_db, tmp_path)
    config_row = engine_configs_repo.create(
        memory_db, "llm", "主配置", "https://api.example.com/v1", "sk-engine-only", "m"
    )
    engine_configs_repo.set_enabled(memory_db, "llm", str(config_row["id"]))

    settings = config.load(memory_db)

    assert settings["llm.api_key"] == "sk-engine-only"
    row = memory_db.execute(
        "SELECT value FROM settings WHERE key = 'llm.api_key'"
    ).fetchone()
    assert row is None or str(row[0]) == ""


def test_load_cleans_legacy_settings_secret_copy(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    secrets.attach(memory_db, tmp_path)
    memory_db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES ('llm.api_key', 'sk-legacy', 0)"
    )
    memory_db.commit()
    config_row = engine_configs_repo.create(
        memory_db, "llm", "主配置", "https://api.example.com/v1", "sk-current", "m"
    )
    engine_configs_repo.set_enabled(memory_db, "llm", str(config_row["id"]))

    settings = config.load(memory_db)

    assert settings["llm.api_key"] == "sk-current"
    row = memory_db.execute(
        "SELECT value FROM settings WHERE key = 'llm.api_key'"
    ).fetchone()
    assert row is None


def _legacy_settings(memory_db: sqlite3.Connection, rows: dict[str, str]) -> None:
    memory_db.executemany(
        "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, 0)",
        list(rows.items()),
    )
    memory_db.commit()


def test_legacy_secret_is_carried_over_when_the_domain_has_no_config_yet(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """跳版本升级：asr/tts 的旧密钥进设置表时还没有各自的配置域（迁移 007 只迁了
    LLM）——第一次启动不能把它当旧副本删掉。在用本地引擎时迁成未启用，不替用户切云端。"""
    secrets.attach(memory_db, tmp_path)
    _legacy_settings(memory_db, {
        "asr.api_key": "sk-legacy-asr",
        "asr.engine": "faster_whisper",
        "asr.cloud_model": "qwen-audio",
    })

    settings = config.load(memory_db)

    rows = engine_configs_repo.list_by_domain(memory_db, "asr_cloud")
    assert len(rows) == 1
    assert rows[0]["enabled"] == 0
    assert rows[0]["model"] == "qwen-audio"
    assert engine_configs_repo.get_secret(memory_db, str(rows[0]["id"])) == "sk-legacy-asr"
    assert settings["asr.api_key"] == ""
    assert settings["asr.engine"] == "faster_whisper"
    gone = memory_db.execute("SELECT value FROM settings WHERE key = 'asr.api_key'").fetchone()
    assert gone is None, "接进配置库之后旧副本才删"


def test_legacy_secret_stays_enabled_when_the_domain_was_in_use(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    secrets.attach(memory_db, tmp_path)
    _legacy_settings(memory_db, {
        "tts.api_key": "sk-legacy-tts",
        "tts.engine": "cosyvoice_cloud",
        "tts.model": "cosyvoice-v2",
    })

    settings = config.load(memory_db)

    enabled = engine_configs_repo.get_enabled(memory_db, "tts_cloud")
    assert enabled is not None and enabled["model"] == "cosyvoice-v2"
    assert settings["tts.api_key"] == "sk-legacy-tts", "正在用的域：迁成已启用，运行时密钥不变"
    assert settings["tts.engine"] == "cosyvoice_cloud"


def test_legacy_llm_secret_without_base_url_is_kept(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """迁移 007 要求 base_url 非空才搬；只填了密钥的旧库落到这里——密钥不能凭空消失。"""
    secrets.attach(memory_db, tmp_path)
    _legacy_settings(memory_db, {"llm.api_key": "sk-legacy-llm", "llm.model": "qwen-max"})

    settings = config.load(memory_db)

    assert settings["llm.api_key"] == "sk-legacy-llm"
    assert settings["llm.model"] == "qwen-max"


def test_get_bool_falls_back_to_defaults_on_missing_key() -> None:
    """布尔键缺省必须按 DEFAULTS 判定：旧设置字典少一个新键，不能把默认开的开关读成关。"""
    assert config.get_bool({}, "subtitle.burn") is True
    assert config.get_bool({}, "export.dedup_jitter") is False
    assert config.get_bool({"subtitle.burn": "0"}, "subtitle.burn") is False
    assert config.get_bool({"subtitle.burn": "true"}, "subtitle.burn") is True


def test_load_normalizes_legacy_faster_whisper_asr_tier(
    memory_db: sqlite3.Connection,
) -> None:
    """旧 faster-whisper 档位名（medium 等）启动时归回默认 audio.cpp 候选。

    不归一的话 missing_assets 报「识别模型 medium 不在本地清单里」并直接拦分析。
    """
    _legacy_settings(memory_db, {"asr.model": "medium"})

    settings = config.load(memory_db)

    assert settings["asr.model"] == "audiocpp-moss-asr"
    stored = memory_db.execute("SELECT value FROM settings WHERE key = 'asr.model'").fetchone()
    assert stored is not None and str(stored[0]) == "audiocpp-moss-asr", "归一结果要落库"


def test_load_keeps_unknown_asr_model_for_loud_failure(
    memory_db: sqlite3.Connection,
) -> None:
    """不认识的候选 id 原样保留：让构建/预检按「未知候选」报错，而不是静默换模型。"""
    _legacy_settings(memory_db, {"asr.model": "audiocpp-unknown"})

    settings = config.load(memory_db)

    assert settings["asr.model"] == "audiocpp-unknown"
