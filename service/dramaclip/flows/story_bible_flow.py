"""剧集档案的装配与保鲜：把分析快照拼成档案，并用 `source_hash` 判断它是否过期。

过期这件事必须由**读的一方**算，不能让写的一方说了算：档案是分析快照的函数，
任何一集重分析或改人工映射，哈希就变；下游拿到 `stale=true` 就知道手上的概括可能
对不上现在的片子（评审文档 Q2「下游不知道过期」的直接落地）。
"""

from __future__ import annotations

from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.narration import story_bible as bible_engine
from dramaclip.flows.narration_inputs import speaker_mapping_of
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import story_bible as story_bible_repo


def _snapshot(context: AppContext, project_id: str) -> tuple[dict[str, Any], str]:
    """读当前分析快照并算出（档案, 哈希）。不改库。"""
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
    payload = bible_engine.build(
        title=str(project.get("name") or ""),
        episodes=episodes,
        analyses=analyses,
        mapping=mapping,
    )
    digest = bible_engine.fingerprint(
        title=str(project.get("name") or ""),
        episodes=episodes,
        analyses=analyses,
        mapping=mapping,
    )
    return payload, digest


def rebuild(context: AppContext, project_id: str) -> dict[str, Any]:
    """重算并落库，返回带 `stale=False` 的记录。

    梗概（`payload.narrative`）是**另一层产物**，重算骨架时原样带回来：它有自己的
    `digest`，过期由读方判——这里顺手清掉的话，用户重算一次档案就得再烧一次模型。
    """
    payload, digest = _snapshot(context, project_id)
    if not payload["analyzed_episodes"]:
        raise ValueError("这个项目还没有分析过任何一集，档案无从谈起")
    previous = story_bible_repo.get(context.conn, project_id)
    if previous is not None:
        # 梗概与故事线候选各自带 digest 判过期，重算骨架时原样带回（见上）。
        for key in ("narrative", "storylines"):
            if previous["payload"].get(key) is not None:
                payload[key] = previous["payload"][key]
    story_bible_repo.save(
        context.conn,
        project_id,
        payload=payload,
        source_hash=digest,
        model=payload["model"],
    )
    record = story_bible_repo.get(context.conn, project_id) or {}
    return {**record, "stale": False}


def status(context: AppContext, project_id: str) -> dict[str, Any]:
    """读档案并现场判过期；没有档案时 `present=False`（不是错误，是还没建）。"""
    record = story_bible_repo.get(context.conn, project_id)
    if record is None:
        return {"present": False, "stale": None, "payload": None, "created_at": None}
    try:
        current = _snapshot(context, project_id)[1]
    except ValueError:
        # 项目没了但档案还在：说"过期"比说"新鲜"安全。
        return {**record, "present": True, "stale": True}
    stale = current != record["source_hash"]
    record["current_hash"] = current
    if stale:
        context.notifier.log(
            "info",
            f"剧集档案已过期（{project_id[:8]}）：分析有更新，下游引用的角色与爆点可能对不上",
        )
    return {**record, "present": True, "stale": stale}


def render_for_api(record: dict[str, Any]) -> dict[str, Any]:
    """把仓储记录压成前端要的形状（payload 原样给，前端自己取用）。"""
    return {
        "present": bool(record.get("present")),
        "stale": record.get("stale"),
        "model": record.get("model"),
        "created_at": record.get("created_at"),
        "payload": record.get("payload"),
    }
