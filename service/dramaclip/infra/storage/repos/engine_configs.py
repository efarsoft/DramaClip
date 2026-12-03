"""engine_configs repo：云端/服务端点配置的多实例存储（按域分组，单启用）。"""

from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from dramaclip.infra import secrets
from dramaclip.infra.clock import now_ms

_COLUMNS = ("id", "domain", "name", "base_url", "api_key", "model", "enabled", "created_at")


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "••••" if value else ""
    return value[:4] + "••••" + value[-4:]


def _row_to_dict(conn: sqlite3.Connection, row: tuple[Any, ...]) -> dict[str, Any]:
    """出参口径：明文 api_key 一律不出仓（裁决：密钥不回显）。消费方要真值走 get_secret。"""
    data = dict(zip(_COLUMNS, row, strict=True))
    plain = secrets.reveal(conn, "engine_configs.api_key", str(data["api_key"]))
    data["api_key_masked"] = _mask(plain)
    data.pop("api_key")
    return data


def get_enabled(conn: sqlite3.Connection, domain: str) -> dict[str, Any] | None:
    """取某域当前启用配置；settings 运行时密钥覆盖只认这一份真相。"""
    row = conn.execute(
        "SELECT id, domain, name, base_url, api_key, model, enabled, created_at"
        " FROM engine_configs WHERE domain = ? AND enabled = 1 LIMIT 1",
        (domain,),
    ).fetchone()
    return _row_to_dict(conn, row) if row else None


def get_secret(conn: sqlite3.Connection, config_id: str) -> str:
    """服务端内部取明文 key（settings 运行时覆盖 / 连通测试用），绝不并入 RPC 出参。"""
    row = conn.execute(
        "SELECT api_key FROM engine_configs WHERE id = ?", (config_id,)
    ).fetchone()
    if row is None:
        return ""
    return secrets.reveal(conn, "engine_configs.api_key", str(row[0]))


def list_by_domain(conn: sqlite3.Connection, domain: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, domain, name, base_url, api_key, model, enabled, created_at"
        " FROM engine_configs WHERE domain = ? ORDER BY created_at",
        (domain,),
    ).fetchall()
    return [_row_to_dict(conn, row) for row in rows]


def get(conn: sqlite3.Connection, config_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, domain, name, base_url, api_key, model, enabled, created_at"
        " FROM engine_configs WHERE id = ?",
        (config_id,),
    ).fetchone()
    return _row_to_dict(conn, row) if row else None


def create(
    conn: sqlite3.Connection,
    domain: str,
    name: str,
    base_url: str,
    api_key: str,
    model: str,
) -> dict[str, Any]:
    config_id = uuid4().hex
    stored_key = secrets.protect(conn, "engine_configs.api_key", api_key)
    conn.execute(
        "INSERT INTO engine_configs"
        " (id, domain, name, base_url, api_key, model, enabled, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
        (config_id, domain, name, base_url, stored_key, model, now_ms()),
    )
    conn.commit()
    config = get(conn, config_id)
    assert config is not None
    return config


def update(
    conn: sqlite3.Connection,
    config_id: str,
    *,
    name: str,
    base_url: str,
    api_key: str,
    model: str,
) -> None:
    stored_key = secrets.protect(conn, "engine_configs.api_key", api_key)
    conn.execute(
        "UPDATE engine_configs SET name = ?, base_url = ?, api_key = ?, model = ? WHERE id = ?",
        (name, base_url, stored_key, model, config_id),
    )
    conn.commit()


def delete(conn: sqlite3.Connection, config_id: str) -> None:
    conn.execute("DELETE FROM engine_configs WHERE id = ?", (config_id,))
    conn.commit()


def set_enabled(conn: sqlite3.Connection, domain: str, config_id: str) -> None:
    """单启用：同域全部清零后再点亮目标配置（同事务）。"""
    with conn:
        conn.execute("UPDATE engine_configs SET enabled = 0 WHERE domain = ?", (domain,))
        conn.execute(
            "UPDATE engine_configs SET enabled = 1 WHERE id = ? AND domain = ?",
            (config_id, domain),
        )


def clear_enabled(conn: sqlite3.Connection, domain: str) -> None:
    """全清启用（切回本地引擎用）：同域全部置 0。"""
    with conn:
        conn.execute("UPDATE engine_configs SET enabled = 0 WHERE domain = ?", (domain,))
