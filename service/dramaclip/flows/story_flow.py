"""故事理解的装配、保鲜与导出：确定性证据层，零 LLM。

与 story_bible_flow 同款「哈希现算过期」：任何一集重分析、改台词或改人工映射，
读的一方立刻看到 `stale=True`。关闭这一层不影响分析/生产/导出链路。
"""

from __future__ import annotations

import json
import re
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.story import aggregate, report
from dramaclip.flows.narration_inputs import speaker_mapping_of
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import story as story_repo

#: 导出时文件名安全化（与 analysis export 同口径）。
_ILLEGAL = re.compile(r'[\\/:*?"<>|]')


def _safe_filename(name: str) -> str:
    return _ILLEGAL.sub("_", name).strip() or "未命名"


def _snapshot(context: AppContext, project_id: str) -> tuple[dict[str, Any], str]:
    """读当前分析快照并算出（StoryUnderstanding, 哈希）。不改库。"""
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")
    settings: dict[str, str] = dict(context.settings)
    for key, value in projects_repo.get_settings(context.conn, project_id).items():
        if value is not None:
            settings[str(key)] = str(value)
    mapping = speaker_mapping_of(settings)
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    analyses: dict[str, dict[str, Any]] = {}
    for episode in episodes:
        record = analysis_repo.get(context.conn, str(episode["id"]))
        if record is not None:
            analyses[str(episode["id"])] = record
    title = str(project.get("name") or "")
    payload = aggregate.build(
        title=title,
        episodes=episodes,
        analyses=analyses,
        mapping=mapping,
    )
    digest = aggregate.fingerprint(
        title=title,
        episodes=episodes,
        analyses=analyses,
        mapping=mapping,
    )
    return payload, digest


def rebuild(context: AppContext, project_id: str) -> dict[str, Any]:
    """重算并落库，返回带 `stale=False` 的记录。"""
    payload, digest = _snapshot(context, project_id)
    if not payload["analyzed_episodes"]:
        raise ValueError("这个项目还没有分析过任何一集，故事理解无从谈起")
    story_repo.save(
        context.conn,
        project_id,
        payload=payload,
        source_hash=digest,
        model=payload["model"],
    )
    record = story_repo.get(context.conn, project_id) or {}
    return {**record, "stale": False}


def status(context: AppContext, project_id: str) -> dict[str, Any]:
    """读故事理解并现场判过期；没有档案时 `present=False`（还没建，不是错误）。"""
    record = story_repo.get(context.conn, project_id)
    if record is None:
        return {
            "present": False,
            "stale": None,
            "model": None,
            "created_at": None,
            "payload": None,
        }
    try:
        current = _snapshot(context, project_id)[1]
    except ValueError:
        return {**record, "present": True, "stale": True}
    stale = current != record["source_hash"]
    if stale:
        context.notifier.log(
            "info",
            f"故事理解已过期（{project_id[:8]}）：分析有更新，建议重新生成",
        )
    return {**record, "present": True, "stale": stale}


def render_for_api(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "present": bool(record.get("present")),
        "stale": record.get("stale"),
        "model": record.get("model"),
        "created_at": record.get("created_at"),
        "payload": record.get("payload"),
    }


def export(context: AppContext, project_id: str) -> dict[str, Any]:
    """把已生成的故事理解导出为 MD + JSON（只读产物，写独立 exports/story 目录）。"""
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")
    record = status(context, project_id)
    payload = record.get("payload") if record.get("present") else None
    if not isinstance(payload, dict):
        raise ValueError("还没有故事理解，先按当前分析生成一份再导出")
    safe_name = _safe_filename(str(project.get("name") or ""))
    out_dir = context.data_dir / "exports" / "story" / safe_name
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{safe_name}_故事理解报告.md"
    json_path = out_dir / f"{safe_name}_故事理解.json"
    md_path.write_text(report.render_markdown(payload), encoding="utf-8")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "ok": True,
        "dir": str(out_dir),
        "md_path": str(md_path),
        "json_path": str(json_path),
    }
