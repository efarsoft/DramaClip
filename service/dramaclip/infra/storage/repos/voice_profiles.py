"""voice_profiles 仓储（0.2.8 A 线）。

一条纪律贯穿全文件：**引用关系不改音色**。归档只打 `archived_at`，被项目引用的行
不硬删（项目可能还要出片、也可能再导回来）；改名不动 `fingerprint`，所以老项目
引用的那一条永远指当初那段声音。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from dramaclip.infra.clock import now_ms

_COLUMNS = (
    "id",
    "name",
    "engine",
    "kind",
    "payload",
    "fingerprint",
    "instruct",
    "lang",
    "derived_from",
    "source",
    "qc",
    "sample_path",
    "volatile",
    "created_at",
    "archived_at",
)

#: kind 的合法取值。写错一个字母就会让卡在界面上「不认识」，所以在仓储口就拦。
KINDS = frozenset({"reference", "preset.local", "preset.cloud", "designed", "cloud_live"})
SOURCES = frozenset({"builtin", "auto", "upload", "cloud_seed", "designed"})


def _decoded(data: dict[str, Any]) -> dict[str, Any]:
    try:
        parsed = json.loads(str(data.get("qc") or "{}"))
    except (TypeError, ValueError):
        parsed = {}
    data["qc"] = parsed if isinstance(parsed, dict) else {}
    data["volatile"] = bool(data.get("volatile"))
    return data


def create(
    conn: sqlite3.Connection,
    *,
    name: str,
    engine: str,
    kind: str,
    payload: str,
    source: str,
    fingerprint: str = "",
    lang: str = "zh",
    instruct: str = "",
    derived_from: str | None = None,
    qc: dict[str, Any] | None = None,
    sample_path: str = "",
    volatile: bool = False,
    profile_id: str | None = None,
    created_at: int | None = None,
) -> dict[str, Any]:
    """建一条音色。id 可指定（内置卡要稳定 id，重装不换）。"""
    if kind not in KINDS:
        raise ValueError(f"未知音色形态: {kind}（可用: {' / '.join(sorted(KINDS))}）")
    if source not in SOURCES:
        raise ValueError(f"未知音色来源: {source}（可用: {' / '.join(sorted(SOURCES))}）")
    pid = profile_id or f"vp_{uuid4().hex[:8]}"
    now = created_at if created_at is not None else now_ms()
    conn.execute(
        "INSERT INTO voice_profiles (id, name, engine, kind, payload, fingerprint, instruct,"
        " lang, derived_from, source, qc, sample_path, volatile, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            pid,
            name,
            engine,
            kind,
            payload,
            fingerprint,
            instruct,
            lang,
            derived_from,
            source,
            json.dumps(qc or {}, ensure_ascii=False),
            sample_path,
            1 if volatile else 0,
            now,
        ),
    )
    conn.commit()
    row = get(conn, pid)
    assert row is not None, "刚写入的音色读不到"
    return row


def get(conn: sqlite3.Connection, profile_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM voice_profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    return None if row is None else _decoded(dict(zip(_COLUMNS, row, strict=True)))


def find_by_fingerprint(conn: sqlite3.Connection, fingerprint: str) -> dict[str, Any] | None:
    """按内容摘要找已有卡（导入查重用）。空摘要不参与——空摘要=「没算成」，
    拿它当键会把所有读不动的文件判成「同一段声音」。

    已归档的不算：用户归档过的那张卡不该因为重新导入一段同样的音就「自己回来了」；
    归档行留着 seed，重新导入会建新卡（内容摘要相同也没关系，两张卡能各自被引用）。
    """
    if not fingerprint:
        return None
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM voice_profiles"
        " WHERE fingerprint = ? AND archived_at IS NULL ORDER BY created_at DESC LIMIT 1",
        (fingerprint,),
    ).fetchone()
    return None if row is None else _decoded(dict(zip(_COLUMNS, row, strict=True)))


def list_all(
    conn: sqlite3.Connection, *, include_archived: bool = False
) -> list[dict[str, Any]]:
    """新建的在前；默认不含已归档。"""
    where = "" if include_archived else " WHERE archived_at IS NULL"
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM voice_profiles{where} ORDER BY created_at DESC"
    ).fetchall()
    return [_decoded(dict(zip(_COLUMNS, row, strict=True))) for row in rows]


def rename(
    conn: sqlite3.Connection, profile_id: str, *, name: str | None = None, lang: str | None = None
) -> dict[str, Any] | None:
    """只动名字与语种。**换音频必须新建 id**——老项目引用的那一条不能变声。"""
    current = get(conn, profile_id)
    if current is None:
        return None
    conn.execute(
        "UPDATE voice_profiles SET name = ?, lang = ? WHERE id = ?",
        (
            name.strip() if name and name.strip() else current["name"],
            (lang or current["lang"] or "zh").strip() or "zh",
            profile_id,
        ),
    )
    conn.commit()
    return get(conn, profile_id)


def archive(conn: sqlite3.Connection, profile_id: str) -> dict[str, Any] | None:
    """软删除：保留 seed/sample，只打时间戳（项目可能还引用、也可能再导回来）。"""
    current = get(conn, profile_id)
    if current is None:
        return None
    if current["archived_at"] is None:
        conn.execute(
            "UPDATE voice_profiles SET archived_at = ? WHERE id = ?", (now_ms(), profile_id)
        )
        conn.commit()
    return get(conn, profile_id)


def referenced_count(conn: sqlite3.Connection, profile_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM projects WHERE voice_profile_id = ?", (profile_id,)
    ).fetchone()
    return int(row[0]) if row is not None else 0


def project_voice_id(conn: sqlite3.Connection, project_id: str) -> str:
    """项目绑定的音色 id；空串 = 跟随全局（旧三级回退）。"""
    row = conn.execute(
        "SELECT voice_profile_id FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    if row is None or row[0] is None:
        return ""
    return str(row[0]).strip()


def set_project_voice(
    conn: sqlite3.Connection, project_id: str, profile_id: str | None
) -> str:
    """绑定/解绑（None 或空串 = 解绑）。已归档的音色不许绑——绑了也出不了片。

    返回实际写入的值（空串=解绑），项目不存在抛 ValueError。
    """
    target = str(profile_id or "").strip()
    row = conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
    if row is None:
        raise ValueError(f"项目不存在: {project_id}")
    if target:
        profile = get(conn, target)
        if profile is None:
            raise ValueError(f"音色不存在: {target}")
        if profile["archived_at"] is not None:
            raise ValueError(f"音色「{profile['name']}」已归档，不能绑定")
        qc = profile.get("qc") or {}
        if profile["kind"] == "reference" and qc.get("usable") is False:
            reason = qc.get("reason") or "参考音质检没过"
            raise ValueError(f"音色「{profile['name']}」还不能用：{reason}")
    conn.execute(
        "UPDATE projects SET voice_profile_id = ?, updated_at = ? WHERE id = ?",
        (target or None, now_ms(), project_id),
    )
    conn.commit()
    return target


def mark_sample(conn: sqlite3.Connection, profile_id: str, sample_path: str) -> None:
    conn.execute(
        "UPDATE voice_profiles SET sample_path = ? WHERE id = ?", (sample_path, profile_id)
    )
    conn.commit()
