"""全篇角色命名建议解析：扫描已分析集 → 归属投票 → 落待确认建议。

这是 M1 的「建议层」：**不直接改 ``speaker.mapping``**。用户在界面采纳后由
采纳用例写正式映射并重建故事档案，避免一次自动误命名直接进入配音/规划链。

当前证据源是 ASR 对白（自报 + 呼语应答归属，见
:mod:`engines.analysis.character_naming`）；OCR 名牌、VL/人脸与 LLM 全篇裁决
是后续证据源，落库结构已用 ``source`` 与 ``evidence`` 预留，不另起表。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.engines.analysis import character_naming
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo


def _segments_of(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    if record is None or not record.get("asr_segments"):
        return []
    raw = record["asr_segments"]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def resolve(context: Any, project_id: str) -> dict[str, Any]:
    """重算本剧规则命名建议并替换未裁决行；已采纳/忽略的决定保留。"""
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")

    episodes = episodes_repo.list_by_project(context.conn, project_id)
    per_episode: list[tuple[int, list[dict[str, Any]]]] = []
    episode_id_by_number: dict[int, str] = {}
    scanned = 0

    for episode in episodes:
        number = int(episode.get("episode_number") or 0)
        episode_id = str(episode["id"])
        record = analysis_repo.get(context.conn, episode_id)
        segments = _segments_of(record)
        if not segments:
            continue
        scanned += 1
        episode_id_by_number[number] = episode_id
        per_episode.append((number, segments))

    suggestions = character_naming.project_naming_suggestions(per_episode)
    rows: list[dict[str, Any]] = []
    for speaker_key, item in suggestions.items():
        number = int(item["episode_number"])
        episode_id = episode_id_by_number.get(number)
        if episode_id is None:  # pragma: no cover - 编号来自同一批 episodes
            continue
        rows.append(
            {
                "episode_id": episode_id,
                "episode_number": number,
                "speaker_key": speaker_key,
                "label": str(item["label"]),
                "name": str(item["name"]),
                "confidence": str(item["confidence"]),
                "score": int(item["score"]),
                "self_reports": int(item["self_reports"]),
                "vocative_replies": int(item["vocative_replies"]),
                "evidence": item["evidence"],
            }
        )

    suggestions_repo.replace_pending(context.conn, project_id, rows)
    pending = suggestions_repo.list_by_project(
        context.conn, project_id, status=suggestions_repo.PENDING
    )
    return {
        "suggestions": pending,
        "generated": len(rows),
        "episodes_scanned": scanned,
    }


def list_suggestions(
    context: Any, project_id: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")
    return suggestions_repo.list_by_project(context.conn, project_id, status=status)
