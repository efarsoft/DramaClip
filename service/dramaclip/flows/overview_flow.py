"""剧空间第一屏（0.2.8 B 线）：一条只读聚合 + 一条独立的梗概生成。

为什么必须是两条 RPC（方案 §13.4）：首屏要「打开就能看懂」，读四本账（项目/集/分析/档案）
一次算完，200ms 内返回；LLM 未配置、端点挂了、模型慢，都不许挡住这一步。所以梗概
单独一条，会调模型、会失败、会过期。合在一起就做不到「不调 LLM 也秒开」。

四本账的口径：
- 集与聚合字段 → `projects.get`（`episode_count` / `analyzed_count` / `plan_count`）
- 未分析集号 → 逐集读分析行；`analysis` 行在但台词空 = 没分析完，宁可算缺
- 题材 → **第 1 集**（`flows/narration.py` 注入 `_genre` 同款口位），第 1 集没分析就
  报「未判定」，不拿第 2 集顶替（否则概览说逆袭、选题按复仇写，同屏两个真相）
- 人物/集摘要 → `story_bibles.payload`（`034` 已有表，不新建）
"""

from __future__ import annotations

import time
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.llm_prompts import system_override
from dramaclip.engines.narration import bible_narrative, plan_inputs
from dramaclip.engines.narration import story_bible as bible_engine
from dramaclip.engines.semantic import llm_client
from dramaclip.flows import story_bible_flow, storyline_flow
from dramaclip.flows.narration_inputs import speaker_mapping_of
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import story_bible as story_bible_repo

_PROMPT_KEY = "prompt.overview_narrative"


def _settings_of(context: AppContext, project_id: str) -> dict[str, str]:
    """全局 + 项目级覆盖（项目说了算），与档案快照同一合并顺序。"""
    merged: dict[str, str] = dict(context.settings)
    for key, value in projects_repo.get_settings(context.conn, project_id).items():
        if value is not None:
            merged[str(key)] = str(value)
    return merged


def _episode_records(
    context: AppContext, episodes: list[dict[str, Any]]
) -> list[tuple[int, dict[str, Any] | None]]:
    """按集号返回分析行；没有分析行的集保留 None，便于进度与取材分别判断。"""
    out: list[tuple[int, dict[str, Any] | None]] = []
    for episode in episodes:
        number = int(episode.get("episode_number") or 0)
        out.append((number, analysis_repo.get(context.conn, str(episode["id"]))))
    return out


def _asr_analyses(
    records: list[tuple[int, dict[str, Any] | None]],
) -> dict[int, dict[str, Any]]:
    """ASR 已完成的集。

    OCR 挖掘阶段会提前写入 OCR-only 快照（ASR 列为空 JSON 数组）；这些集可参与
    剧情草稿，但不能计入概览的“已转写集数”和“继续分析”进度。
    """
    return {
        number: record
        for number, record in records
        if record is not None and bible_engine.has_asr_dialogue(record)
    }


def _dialogue_numbers(records: list[tuple[int, dict[str, Any] | None]]) -> list[int]:
    """当前快照中确有 OCR 或 ASR 台词、可进入剧情产物 digest 的集号。"""
    return sorted(
        number
        for number, record in records
        if record is not None and bible_engine.has_dialogue(record)
    )


def _narrative_view(
    narrative: dict[str, Any] | None, *, digest: str | None, configured: bool
) -> dict[str, Any]:
    """梗概的对外形状：state 只有四态，页面按 state 说话，不猜字段缺省。"""
    if not configured:
        return {"state": "unavailable", "logline": None, "throughline": None,
                "basis_episodes": [], "stale": None, "failure": None, "at": None}
    if narrative is None:
        return {"state": "empty", "logline": None, "throughline": None,
                "basis_episodes": [], "stale": None, "failure": None, "at": None}
    stale = bool(digest) and narrative.get("digest") != digest
    state = str(narrative.get("state") or "ready")
    return {
        "state": "failed" if state == "failed" else "ready",
        "logline": narrative.get("logline"),
        "throughline": narrative.get("throughline"),
        "basis_episodes": list(narrative.get("basis_episodes") or []),
        "stale": stale if state != "failed" else None,
        "failure": narrative.get("failure"),
        "at": narrative.get("at"),
    }


def _next_step(project: dict[str, Any], pending: list[int]) -> dict[str, str]:
    """下一步状态机：只给一个动作，顺序即优先级（方案 §13.3）。"""
    total = int(project.get("episode_count") or 0)
    analyzed = int(project.get("analyzed_count") or 0)
    plans = int(project.get("plan_count") or 0)
    if total == 0:
        return {"kind": "intake", "label": "去加素材", "reason": "这部剧还没有放进素材"}
    if analyzed == 0:
        return {
            "kind": "analysis",
            "label": "开始分析",
            "reason": f"共 {total} 集，还没有一集转写过",
        }
    if pending:
        return {
            "kind": "analysis",
            "label": f"继续分析第 {pending[0]} 集",
            "reason": f"还有 {len(pending)} 集没分析（已分析 {analyzed}/{total}）",
        }
    if plans == 0:
        return {"kind": "planning", "label": "去规划", "reason": "转写齐了，还没有出片方案"}
    return {"kind": "export", "label": "去出片", "reason": f"已有 {plans} 个方案，可以直接出片"}


def build(context: AppContext, project_id: str) -> dict[str, Any]:
    """只读聚合：**不碰 LLM**，也不写库。"""
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    records = _episode_records(context, episodes)
    analyses = _asr_analyses(records)
    analyzed = sorted(analyses)
    dialogue_numbers = _dialogue_numbers(records)
    pending = sorted(
        int(episode.get("episode_number") or 0)
        for episode in episodes
        if int(episode.get("episode_number") or 0) not in analyses
    )
    first = min((int(ep.get("episode_number") or 0) for ep in episodes), default=0)
    first_record = analyses.get(first) or {}
    genre = str(first_record["genre"]) if first_record.get("genre") else None
    state = story_bible_flow.status(context, project_id)
    payload = state.get("payload") or None
    settings = _settings_of(context, project_id)
    configured = llm_client.is_configured(settings)
    # 进度口径的 `analyzed` 只认 ASR 完成集；梗概/故事线 digest 则按当前快照里
    # 实际有 OCR/ASR 台词的集计算。哈希用实时算出的 current_hash，而不是旧档案行
    # 里的 source_hash，这样新一集落库但档案尚未重建时也能正确标过期。
    current_hash = str(state.get("current_hash") or state.get("source_hash") or "")
    digest = None
    if payload is not None and current_hash:
        digest = bible_narrative.digest(
            current_hash, dialogue_numbers, str(settings.get("llm.model") or "")
        )
    storyline_digest = None
    if payload is not None and current_hash:
        storyline_digest = storyline_flow.digest(
            current_hash, dialogue_numbers, str(settings.get("llm.model") or "")
        )
    archive = payload.get("storylines") if payload else None
    storylines = storyline_flow.view(
        archive if isinstance(archive, dict) else None,
        digest_value=storyline_digest,
        configured=configured,
    )
    return {
        "project": project,
        "analyzed_numbers": analyzed,
        "pending_episodes": pending,
        "genre": genre,
        "bible": story_bible_flow.render_for_api(state),
        "narrative": _narrative_view(payload.get("narrative") if payload else None,
                                     digest=digest, configured=configured),
        "storylines": storylines,
        "next_step": _next_step(project, pending),
    }


def generate_storylines(
    context: AppContext, project_id: str, *, force: bool = False
) -> dict[str, Any]:
    """概览「重新生成/生成故事线」入口：与批次收尾生成共用 storyline_flow。"""
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在：{project_id}")
    try:
        return storyline_flow.generate(context, project_id, force=force)
    except ValueError as exc:
        raise ValueError(f"还没有可提炼故事线的分析：{exc}") from exc


def _ensure_fresh_bible(context: AppContext, project_id: str) -> dict[str, Any]:
    """显式生成梗概前把档案骨架追平到当前分析，返回最新档案行。

    读概览（`build`）刻意不重建、不调模型；但用户主动生成/重新生成时，若骨架还停在
    旧分析，必须先 rebuild：否则 prompt 只看得到旧集，模型即便引用了新分析的集号，
    也会因 `basis_episodes` 越界被整份丢弃，页面表现为「重新生成也追不上新分析」。
    `rebuild` 会原样保留旧梗概（见 `story_bible_flow.rebuild`），不会烧掉已有文案。
    零真分析集时 rebuild 抛 ValueError，由调用方包成可行动的梗概错误。
    """
    state = story_bible_flow.status(context, project_id)
    if state.get("present") and not state.get("stale"):
        record = story_bible_repo.get(context.conn, project_id)
        if record is not None:
            return record
    try:
        story_bible_flow.rebuild(context, project_id)
    except ValueError as exc:
        raise ValueError(f"还没有可写梗概的分析：{exc}") from exc
    record = story_bible_repo.get(context.conn, project_id)
    if record is None:  # pragma: no cover - rebuild 成功必落库，仅防御
        raise ValueError("档案建立失败：没有可引用的分析快照")
    return record


def generate_narrative(
    context: AppContext, project_id: str, *, force: bool = False
) -> dict[str, Any]:
    """生成/重试梗概，写回 `story_bibles.payload.narrative`。

    `force=False` 且缓存新鲜 → 一次模型都不调（页面「重生成」才传 `force=True`）。
    无论是否 force，生成前都会先把档案骨架追平到最新分析（见 `_ensure_fresh_bible`）。
    """
    record = _ensure_fresh_bible(context, project_id)
    payload = dict(record["payload"])
    analyzed = bible_narrative.analyzed_numbers(payload)
    settings = _settings_of(context, project_id)
    if not llm_client.is_configured(settings):
        return _narrative_view(None, digest=None, configured=False)
    model = str(settings.get("llm.model") or "")
    digest = bible_narrative.digest(str(record["source_hash"]), analyzed, model)
    cached = payload.get("narrative")
    if not force and cached is not None and cached.get("digest") == digest:
        return _narrative_view(cached, digest=digest, configured=True)

    speaker_mapping = _speaker_mapping(settings)
    samples, visuals = _episode_evidence(
        context, project_id, payload, speaker_mapping
    )
    try:
        client = llm_client.client_for(settings, site="剧集梗概")
        raw = client.chat_json(
            system_override(settings, _PROMPT_KEY) or bible_narrative.SYSTEM_PROMPT,
            bible_narrative.build_user_prompt(payload, samples, visuals),
        )
    except llm_client.LlmUnavailable:
        return _narrative_view(None, digest=None, configured=False)
    except Exception as error:  # noqa: BLE001 —— 端点超时/限流/坏 JSON 都算「这次没写成」
        return _save(context, payload, project_id, record, _failed(error), digest=digest)
    parsed = bible_narrative.parse(raw, analyzed=set(analyzed))
    if parsed is None:
        reason = "模型给的集号不在已分析范围内（或没写内容），整份丢弃"
        return _save(context, payload, project_id, record, _failed(reason), digest=digest)
    saved = {
        **parsed,
        "model": model,
        "at": int(time.time() * 1000),
        "digest": digest,
        "state": "ready",
    }
    return _save(context, payload, project_id, record, saved, digest=digest)


def _speaker_mapping(settings: dict[str, Any]) -> dict[str, str]:
    return speaker_mapping_of(settings)


def _episode_evidence(
    context: AppContext,
    project_id: str,
    payload: dict[str, Any],
    speaker_mapping: dict[str, str],
) -> tuple[
    dict[int, list[dict[str, Any]]],
    dict[int, list[dict[str, Any]]],
]:
    """集号 → 完整时间轴对白与 VL 画面观察（从分析快照取，不拿 summary 标签充数）。"""
    by_number = {
        int(episode.get("episode_number") or 0): str(episode["id"])
        for episode in episodes_repo.list_by_project(context.conn, project_id)
    }
    dialogues: dict[int, list[dict[str, Any]]] = {}
    visuals: dict[int, list[dict[str, Any]]] = {}
    for entry in payload.get("episodes") or []:
        number = int(entry.get("no") or 0)
        episode_id = by_number.get(number)
        if episode_id is None:
            continue
        record = analysis_repo.get(context.conn, episode_id)
        if record is None:
            continue
        dialogues[number] = bible_engine.dialogue_evidence(
            record, speaker_mapping, number
        )
        frames = plan_inputs.visual_frames_of(record.get("visual_track"))
        if frames:
            visuals[number] = frames
    return dialogues, visuals


def _failed(reason: object) -> dict[str, Any]:
    text = " ".join(str(reason).split())[:160]
    return {
        "state": "failed",
        "failure": text,
        "at": int(time.time() * 1000),
        "logline": None,
        "throughline": None,
        "basis_episodes": [],
    }


def _save(
    context: AppContext,
    payload: dict[str, Any],
    project_id: str,
    record: dict[str, Any],
    narrative: dict[str, Any],
    *,
    digest: str,
) -> dict[str, Any]:
    """写回 payload.narrative：档案骨架不动，只换一个键（不新增列）。"""
    payload["narrative"] = narrative
    story_bible_repo.save(
        context.conn,
        project_id,
        payload=payload,
        source_hash=str(record["source_hash"]),
        model=record.get("model"),
    )
    return _narrative_view(narrative, digest=digest, configured=True)
