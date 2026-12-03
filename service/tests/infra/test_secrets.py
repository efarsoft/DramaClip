"""密钥落盘加密：存量明文迁移、写读往返、非密钥键不加密。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from dramaclip.infra import secrets
from dramaclip.infra.storage import backup, db
from dramaclip.infra.storage.repos import engine_configs
from dramaclip.infra.storage.repos import settings as settings_repo


def _raw(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return "" if row is None else str(row[0])


def test_secret_roundtrip_and_raw_db_has_only_ciphertext(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    secrets.attach(memory_db, tmp_path)
    settings_repo.set_value(memory_db, "llm.api_key", "sk-real-secret")
    settings_repo.set_value(memory_db, "llm.base_url", "https://api.example/v1")

    stored = _raw(memory_db, "llm.api_key")
    assert stored.startswith("enc:v1:")
    assert "sk-real-secret" not in stored
    assert settings_repo.get_all(memory_db)["llm.api_key"] == "sk-real-secret"
    assert _raw(memory_db, "llm.base_url") == "https://api.example/v1"


def test_migrate_existing_plaintext_keys(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    memory_db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, 0)",
        ("vision.cloud_api_key", "sk-old-plain"),
    )
    memory_db.commit()

    secrets.attach(memory_db, tmp_path, migrate=True)

    assert "sk-old-plain" not in _raw(memory_db, "vision.cloud_api_key")
    assert settings_repo.get_all(memory_db)["vision.cloud_api_key"] == "sk-old-plain"


def test_empty_secret_stays_empty(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    secrets.attach(memory_db, tmp_path)
    settings_repo.set_value(memory_db, "asr.api_key", "")
    assert _raw(memory_db, "asr.api_key") == ""


def test_readonly_connection_shares_the_same_key(tmp_path: Path) -> None:
    """读连接是裸 sqlite3 子类，也必须能解开主连接写下的密文（prompts 读设置）。"""
    db_file = tmp_path / "dramaclip.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    secrets.attach(write_conn, tmp_path)
    settings_repo.set_value(write_conn, "llm.api_key", "sk-ro-secret")
    write_conn.close()

    read_conn = db.connect_readonly(db_file)
    try:
        secrets.attach(read_conn, tmp_path, create=False)
        assert settings_repo.get_all(read_conn)["llm.api_key"] == "sk-ro-secret"
    finally:
        read_conn.close()


def test_engine_config_key_is_encrypted_at_rest(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    secrets.attach(memory_db, tmp_path)
    created = engine_configs.create(
        memory_db, "llm", "主配置", "https://api.example.com", "sk-engine-secret", "m"
    )
    raw = memory_db.execute(
        "SELECT api_key FROM engine_configs WHERE id = ?", (created["id"],)
    ).fetchone()
    assert raw is not None and secrets.is_encrypted(str(raw[0]))
    assert "sk-engine-secret" not in str(raw[0])
    assert engine_configs.get_secret(memory_db, str(created["id"])) == "sk-engine-secret"
    assert created["api_key_masked"].startswith("sk-e")


def test_backup_contains_only_ciphertext(tmp_path: Path) -> None:
    db_file = tmp_path / "dramaclip.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    secrets.attach(write_conn, tmp_path)
    settings_repo.set_value(write_conn, "llm.api_key", "sk-backup-secret")
    write_conn.close()

    snapshot = backup.backup_database(db_file, keep=1)
    assert snapshot is not None
    backup_conn = sqlite3.connect(snapshot)
    try:
        rows = " ".join(
            str(value) for value in backup_conn.execute("SELECT value FROM settings").fetchall()
        )
        assert "sk-backup-secret" not in rows
        cipher_row = backup_conn.execute(
            "SELECT value FROM settings WHERE key = 'llm.api_key'"
        ).fetchone()
        assert cipher_row is not None
        assert secrets.is_encrypted(str(cipher_row[0]))
    finally:
        backup_conn.close()


def test_missing_key_with_encrypted_database_fails_without_creating_new_key(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "dramaclip.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    secrets.attach(write_conn, tmp_path)
    settings_repo.set_value(write_conn, "llm.api_key", "sk-needs-key")
    write_conn.close()
    (tmp_path / "secrets.key").unlink()

    reopened = db.connect(db_file)
    try:
        with pytest.raises(secrets.SecretStorageError, match="secrets.key.*缺失"):
            secrets.attach(reopened, tmp_path, migrate=True)
        assert not (tmp_path / "secrets.key").exists()
    finally:
        reopened.close()


def test_wrong_key_fails_during_startup_validation(tmp_path: Path) -> None:
    db_file = tmp_path / "dramaclip.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    secrets.attach(write_conn, tmp_path)
    settings_repo.set_value(write_conn, "llm.api_key", "sk-wrong-key")
    write_conn.close()
    (tmp_path / "secrets.key").write_bytes(b"x" * 32)

    reopened = db.connect(db_file)
    try:
        with pytest.raises(secrets.SecretStorageError, match="不匹配|损坏"):
            secrets.attach(reopened, tmp_path, migrate=True)
    finally:
        reopened.close()


def test_corrupted_key_length_fails_before_database_use(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    (tmp_path / "secrets.key").write_bytes(b"short")
    with pytest.raises(secrets.SecretStorageError, match="损坏"):
        secrets.attach(memory_db, tmp_path)

