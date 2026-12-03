"""API Key 落盘加密（AES-GCM，按连接绑定 codec）。

保护两处密钥：``settings`` 的密钥类键（``*.api_key`` / ``*.token``）与
``engine_configs.api_key``。写库前加密成 ``enc:v1:<nonce>:<ciphertext>``，
读库后解密到内存。密钥文件在数据目录下 ``secrets.key``（32 字节，权限
0600）；备份只含库文件，因此备份里只有密文。

codec 挂在生产用的 ``SerializedConnection`` 实例属性上，不设进程级单例：
- 生产连接由 ``ServiceApp`` 在启动时 attach，读连接同样 attach；
- 测试/工具临时连接没有 codec 时按明文处理，既有夹具不需要全局重置。
"""

from __future__ import annotations

import base64
import contextlib
import os
import sqlite3
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_PREFIX = "enc:v1:"
_KEY_BYTES = 32
_SECRET_SUFFIXES = ("api_key", "token")
_CODEC_ATTR = "_dramaclip_secret_box"


def is_secret_key(key: str) -> bool:
    """按尾段认密钥键：``vision.cloud_api_key`` 也命中（历史上漏过它）。"""
    return key.rsplit(".", 1)[-1].endswith(_SECRET_SUFFIXES)


def is_encrypted(value: str) -> bool:
    return value.startswith(_PREFIX)


class SecretBox:
    """单个数据目录的加解密器。密钥只在内存与 0600 文件里，不进 settings 表。"""

    def __init__(self, key: bytes) -> None:
        if len(key) != _KEY_BYTES:
            raise ValueError("secrets.key 长度必须是 32 字节")
        self._aead = AESGCM(key)

    def encrypt(self, plain: str) -> str:
        nonce = os.urandom(12)
        cipher = self._aead.encrypt(nonce, plain.encode("utf-8"), None)
        nonce_b64 = base64.b64encode(nonce).decode("ascii")
        cipher_b64 = base64.b64encode(cipher).decode("ascii")
        return f"{_PREFIX}{nonce_b64}:{cipher_b64}"

    def decrypt(self, stored: str) -> str:
        if not is_encrypted(stored):
            return stored
        try:
            nonce_b64, cipher_b64 = stored[len(_PREFIX):].split(":", 1)
            nonce = base64.b64decode(nonce_b64)
            cipher = base64.b64decode(cipher_b64)
            return self._aead.decrypt(nonce, cipher, None).decode("utf-8")
        except (ValueError, TypeError, InvalidTag) as exc:
            raise SecretStorageError("密钥字段解密失败：secrets.key 与库不匹配或内容损坏") from exc


class SecretStorageError(RuntimeError):
    """密钥文件/密文损坏：宁可启动失败，也不把密文当明文回给引擎。"""


def _encrypted_secret_rows(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """列出库内密文密钥；表不存在（首启迁移前）按空处理。"""
    rows: list[tuple[str, str, str]] = []
    try:
        for key, value in conn.execute("SELECT key, value FROM settings").fetchall():
            key_text, value_text = str(key), str(value)
            if is_secret_key(key_text) and is_encrypted(value_text):
                rows.append(("settings", key_text, value_text))
    except sqlite3.OperationalError:
        pass
    try:
        for row_id, value in conn.execute("SELECT id, api_key FROM engine_configs").fetchall():
            value_text = str(value)
            if is_encrypted(value_text):
                rows.append(("engine_configs", str(row_id), value_text))
    except sqlite3.OperationalError:
        pass
    return rows


def validate(conn: sqlite3.Connection, box: SecretBox) -> None:
    """启动时验证现有密文都能解开，错误 key 在业务启动前明确失败。"""
    for table, row_id, stored in _encrypted_secret_rows(conn):
        try:
            box.decrypt(stored)
        except SecretStorageError as exc:
            raise SecretStorageError(
                f"secrets.key 与数据库不匹配或密文损坏（{table} {row_id}）"
            ) from exc


def attach(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    create: bool = True,
    migrate: bool = False,
) -> SecretBox:
    """给连接绑定数据目录的 key；生产启动与只读连接各调一次。

    ``migrate=True`` 时同一入口把存量明文密钥转密文，启动装配不必写两行。
    库内已有密文而 key 缺失时绝不新建 key：宁可以明确错误退出，也不生成一把
    永远解不开旧数据的新钥匙。
    """
    key_path = data_dir / "secrets.key"
    if not key_path.exists() and _encrypted_secret_rows(conn):
        raise SecretStorageError(
            "数据库包含加密密钥，但 secrets.key 缺失；请从完整数据目录备份恢复 "
            "secrets.key，或使用迁移前的数据库备份"
        )
    box = load_or_create(key_path, create=create)
    setattr(conn, _CODEC_ATTR, box)
    validate(conn, box)
    if migrate:
        migrate_settings(conn)
        migrate_engine_configs(conn)
    return box


def codec(conn: sqlite3.Connection) -> SecretBox | None:
    return getattr(conn, _CODEC_ATTR, None)


def load_or_create(path: Path, *, create: bool) -> SecretBox:
    if path.exists():
        key = path.read_bytes()
        if len(key) != _KEY_BYTES:
            raise SecretStorageError(f"secrets.key 损坏（期望 32 字节，实际 {len(key)}）: {path}")
        return SecretBox(key)
    if not create:
        raise SecretStorageError(f"密钥文件不存在，只读连接不能创建: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(_KEY_BYTES)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # 并发启动：另一个进程刚建好，读它的，绝不覆盖。
        return load_or_create(path, create=False)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return SecretBox(key)


def protect(conn: sqlite3.Connection, key: str, value: str) -> str:
    """写库前的值变换：只对非空、未加密的密钥键加密。"""
    if not is_secret_key(key) or value == "" or is_encrypted(value):
        return value
    box = codec(conn)
    return value if box is None else box.encrypt(value)


def reveal(conn: sqlite3.Connection, key: str, stored: str) -> str:
    """读库后的值变换：密钥键的密文必须能解；无 codec 时遇密文报错。"""
    if not is_secret_key(key) or not is_encrypted(stored):
        return stored
    box = codec(conn)
    if box is None:
        raise SecretStorageError(f"连接未绑定 secrets.key，无法解密 {key}")
    return box.decrypt(stored)


def migrate_settings(conn: sqlite3.Connection) -> int:
    """把存量明文 settings 密钥就地转密文；表不存在（首启迁移前）返回 0。"""
    return _migrate_column(conn, "settings", "key", "value", only_secret_names=True)


def migrate_engine_configs(conn: sqlite3.Connection) -> int:
    """把存量 engine_configs.api_key 就地转密文。"""
    return _migrate_column(conn, "engine_configs", "id", "api_key")


def _migrate_column(
    conn: sqlite3.Connection,
    table: str,
    pk_col: str,
    value_col: str,
    *,
    only_secret_names: bool = False,
) -> int:
    box = codec(conn)
    if box is None:
        return 0
    try:
        rows = conn.execute(f"SELECT {pk_col}, {value_col} FROM {table}").fetchall()
    except sqlite3.OperationalError:
        return 0
    updates = [
        (box.encrypt(str(value)), str(pk))
        for pk, value in rows
        if value not in (None, "")
        and not is_encrypted(str(value))
        and (not only_secret_names or is_secret_key(str(pk)))
    ]
    if updates:
        conn.executemany(f"UPDATE {table} SET {value_col} = ? WHERE {pk_col} = ?", updates)
        conn.commit()
    return len(updates)
