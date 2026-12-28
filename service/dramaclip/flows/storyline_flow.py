"""项目级故事线候选：分析批次跑完后沉淀「这剧能切哪几条线」，概览直接展示、
规划纯原片时优先从候选池选线（候选被用完再新开线）。

为什么要求「批次跑完只生成一次」而不是逐集生成：
- 故事线必须跨集看（埋线→升级→爆点→停在悬念），只看一集看不出因果链；
- 逐集重算会让选题模型反复烧 token，还会在分析进行到一半时把过渡态的集号写进档案。

缓存口径：`digest = 分析快照 source_hash + 已分析集号 + 模型 + 提示词版本`。
批次结束、换批选集或重分析任何一集，source_hash 变 → 旧候选自动判过期（照常展示 + 可重生成）。
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines.narration import angles, bible_narrative
from dramaclip.engines.narration import story_bible as bible_engine
from dramaclip.engines.semantic import llm_client
from dramaclip.flows import story_bible_flow
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import story_bible as story_bible_repo

CANDIDATE_COUNT = 5
MODEL_TAG = "storyline-archive/v1"


def _settings_of(context: AppContext, project_id: str) -> dict[str, str]:
    merged: dict[str, str] = dict(context.settings)
    for key, value in projects_repo.get_settings(context.conn, project_id).items():
        if value is not None:
            merged[str(key)] = str(value)
    return merged


def digest(source_hash: str, analyzed: list[int], model: str) -> str:
    """候选新鲜度：分析快照 + 参与集号 + 模型 + 提示词版本，任一变化即过期。"""
    seed = "|".join([MODEL_TAG, source_hash, model, ",".join(str(n) for n in analyzed)])
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()


def view(
    archive: dict[str, Any] | None, *, digest_value: str | None, configured: bool
) -> dict[str, Any]:
    """对外形状：state 只给四态，页面按 state 说话，不猜字段缺省。"""
    base: dict[str, Any] = {
        "items": [],
        "basis_episodes": [],
        "dialogue_basis": None,
        "stale": None,
        "failure": None,
        "at": None,
    }
    if archive is None:
        return {**base, "state": "empty" if configured else "unavailable"}
    stale = bool(digest_value) and archive.get("digest") != digest_value
    state = str(archive.get("state") or "ready")
    if state == "failed":
        return {
            **base,
            "state": "failed",
            "failure": archive.get("failure"),
            "at": archive.get("at"),
        }
    return {
        **base,
        "state": "ready",
        "items": list(archive.get("items") or []),
        "basis_episodes": list(archive.get("basis_episodes") or []),
        "dialogue_basis": archive.get("dialogue_basis"),
        "stale": stale,
        "at": archive.get("at"),
    }


def _beat(beat: Any) -> dict[str, Any] | None:
    if beat is None:
        return None
    return {"episode": int(beat.episode), "quote": str(beat.quote)}


def serialize(brief: angles.AngleBrief) -> dict[str, Any]:
    """选题 brief → 档案里的故事线条目（与方案 plan_data.storyline 同形，概览/规划共用）。"""
    return {
        "name": brief.name,
        "reason": brief.reason,
        "episodes": sorted({int(number) for number in brief.episode_numbers}),
        "beats": [_beat(beat) for beat in brief.beats if beat is not None],
        "climax": _beat(brief.climax),
        "ending": _beat(brief.ending),
    }


def _analyzed_episodes(context: AppContext, project_id: str) -> list[dict[str, Any]]:
    """取已有 ASR 或 OCR 台词的集；OCR-only 集只参与草稿，不代表整集分析完成。"""
    out: list[dict[str, Any]] = []
    for episode in episodes_repo.list_by_project(context.conn, project_id):
        record = analysis_repo.get(context.conn, str(episode["id"]))
        if record is not None and bible_engine.has_dialogue(record):
            out.append(episode)
    return out


def _ensure_bible(context: AppContext, project_id: str) -> dict[str, Any]:
    state = story_bible_flow.status(context, project_id)
    if state.get("present") and not state.get("stale"):
        record = story_bible_repo.get(context.conn, project_id)
        if record is not None:
            return record
    story_bible_flow.rebuild(context, project_id)
    record = story_bible_repo.get(context.conn, project_id)
    if record is None:  # pragma: no cover - rebuild 成功必落库，仅防御
        raise ValueError("档案建立失败：没有可引用的分析快照")
    return record


def ready_candidates(context: AppContext, project_id: str) -> list[dict[str, Any]]:
    """规划取用的候选池：只返回新鲜（未过期）的 ready 条目，过期/失败一律空表。"""
    state = story_bible_flow.status(context, project_id)
    if not state.get("present") or state.get("stale"):
        return []
    payload = state.get("payload") or {}
    archive = payload.get("storylines")
    if not isinstance(archive, dict) or archive.get("state") != "ready":
        return []
    return [item for item in archive.get("items") or [] if isinstance(item, dict)]


def generate(context: AppContext, project_id: str, *, force: bool = False) -> dict[str, Any]:
    """生成/重生成项目故事线候选，写回 `story_bibles.payload.storylines`。

    一次批次只调一次：调用方在整批分析收尾时调用（`force=False`）；用户在概览点
    「重新生成」才传 `force=True`。缓存新鲜时一次模型都不调。
    """
    record = _ensure_bible(context, project_id)
    payload = dict(record["payload"])
    analyzed = bible_narrative.analyzed_numbers(payload)
    settings = _settings_of(context, project_id)
    configured = llm_client.is_configured(settings)
    model = str(settings.get("llm.model") or "")
    digest_value = digest(str(record["source_hash"]), analyzed, model)
    cached = payload.get("storylines")
    if (
        not force
        and isinstance(cached, dict)
        and cached.get("state") == "ready"
        and cached.get("digest") == digest_value
    ):
        return view(cached, digest_value=digest_value, configured=configured)
    if not configured:
        return view(
            cached if isinstance(cached, dict) else None,
            digest_value=digest_value,
            configured=False,
        )

    from dramaclip.flows import narration as narration_flow

    try:
        episodes = _analyzed_episodes(context, project_id)
        if not episodes:
            raise ValueError("还没有可用于提炼的字幕或转写，无从提炼故事线")
        episode_inputs = narration_flow._inject_run_settings(  # noqa: SLF001 - 与规划同一套装配
            context, settings, episodes, ["raw_clip"]
        )
        briefs = angles.select_angles(
            "raw_clip",
            mode_label="纯原片剪辑",
            k=CANDIDATE_COUNT,
            episode_inputs=episode_inputs,
            settings=settings,
            excluded=[],
            trace_dir=llm_trace_dir(context),
            zero_copy=True,
        )
    except llm_client.LlmUnavailable:
        return view(
            cached if isinstance(cached, dict) else None,
            digest_value=digest_value,
            configured=False,
        )
    except Exception as error:  # noqa: BLE001 - 端点超时/限流/坏 JSON 都算「这次没写成」
        return _save(
            context, payload, project_id, record, _failed(error), digest_value=digest_value
        )

    archive = {
        "state": "ready",
        "items": [serialize(brief) for brief in briefs],
        "basis_episodes": analyzed,
        "dialogue_basis": payload.get("dialogue_basis"),
        "model": model,
        "at": int(time.time() * 1000),
        "digest": digest_value,
    }
    return _save(context, payload, project_id, record, archive, digest_value=digest_value)


def _failed(reason: object) -> dict[str, Any]:
    text = " ".join(str(reason).split())[:160]
    return {"state": "failed", "failure": text, "items": [], "at": int(time.time() * 1000)}


def _save(
    context: AppContext,
    payload: dict[str, Any],
    project_id: str,
    record: dict[str, Any],
    archive: dict[str, Any],
    *,
    digest_value: str,
) -> dict[str, Any]:
    """写回 payload.storylines：档案骨架与梗概不动，只换一个键。"""
    payload["storylines"] = archive
    story_bible_repo.save(
        context.conn,
        project_id,
        payload=payload,
        source_hash=str(record["source_hash"]),
        model=record.get("model"),
    )
    return view(archive, digest_value=digest_value, configured=True)
