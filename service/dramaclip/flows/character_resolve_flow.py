"""全篇角色命名建议解析：扫描已分析集 → 归属投票 → 落待确认建议。

这是 M1 的「建议层」：**不直接改 ``speaker.mapping``**。用户在界面采纳后由
采纳用例写正式映射并重建故事档案，避免一次自动误命名直接进入配音/规划链。

当前证据源是 ASR 对白（自报 + 呼语应答归属，见
:mod:`engines.analysis.character_naming`）；OCR 名牌、VL/人脸与 LLM 全篇裁决
是后续证据源，落库结构已用 ``source`` 与 ``evidence`` 预留，不另起表。
"""

from __future__ import annotations

import json
import time
from typing import Any

from dramaclip.engines.analysis import character_llm, character_naming
from dramaclip.engines.analysis.speaker_identity import speaker_key
from dramaclip.engines.semantic import llm_client
from dramaclip.flows import story_bible_flow
from dramaclip.infra import config, metrics
from dramaclip.infra.cloud_errors import classify_cloud_error
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo

SPEAKER_MAPPING_KEY = config.SPEAKER_MAPPING_KEY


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


def _load_dialogue(
    context: Any, project_id: str
) -> tuple[dict[int, str], list[tuple[int, list[dict[str, Any]]]], int]:
    """扫已分析集，返回 集号→episode_id、(集号, 台词段) 列表、扫描集数。"""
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
    return episode_id_by_number, per_episode, scanned


def _rule_rows(
    episode_id_by_number: dict[int, str],
    per_episode: list[tuple[int, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    suggestions = character_naming.project_naming_suggestions(per_episode)
    rows: list[dict[str, Any]] = []
    for suggestion_key, item in suggestions.items():
        number = int(item["episode_number"])
        episode_id = episode_id_by_number.get(number)
        if episode_id is None:  # pragma: no cover - 编号来自同一批 episodes
            continue
        rows.append(
            {
                "episode_id": episode_id,
                "episode_number": number,
                "speaker_key": suggestion_key,
                "label": str(item["label"]),
                "name": str(item["name"]),
                "confidence": str(item["confidence"]),
                "score": int(item["score"]),
                "self_reports": int(item["self_reports"]),
                "vocative_replies": int(item["vocative_replies"]),
                "evidence": item["evidence"],
                "source": "rule",
            }
        )
    return rows


def _settings_of(context: Any, project_id: str) -> dict[str, str]:
    """全局模型配置叠加项目级覆盖（与概览梗概同一合并顺序）。"""
    merged: dict[str, str] = dict(getattr(context, "settings", {}) or {})
    for key, value in projects_repo.get_settings(context.conn, project_id).items():
        if value is not None:
            merged[str(key)] = str(value)
    return merged


def resolve(context: Any, project_id: str) -> dict[str, Any]:
    """重算本剧规则命名建议并替换未裁决行；已采纳/忽略的决定保留。"""
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")

    episode_ids, per_episode, scanned = _load_dialogue(context, project_id)
    rows = _rule_rows(episode_ids, per_episode)

    suggestions_repo.replace_pending(context.conn, project_id, rows, source="rule")
    pending = suggestions_repo.list_by_project(
        context.conn, project_id, status=suggestions_repo.PENDING
    )
    return {
        "suggestions": pending,
        "generated": len(rows),
        "episodes_scanned": scanned,
    }


def _record_ai_event(context: Any, **fields: Any) -> None:
    """落一条手动 AI 角色解析指标；未装配 data_dir（纯函数测试）时静默。

    只记状态、墙钟、候选计数与稳定错误分类，不记对白、人名、异常正文或端点。
    观测失败不反咬交互主流程（metrics 自身吞写盘错误）。
    """
    data_dir = getattr(context, "data_dir", None)
    if data_dir is None:
        return
    metrics.record(data_dir, "character_resolve_ai", **fields)


def _record_ai_failure(context: Any, started: float, exc: BaseException) -> None:
    kind, http_status = classify_cloud_error(exc)
    fields: dict[str, Any] = {
        "status": "failed",
        "wall_s": round(max(0.0, time.perf_counter() - started), 3),
        "error_kind": kind,
    }
    if http_status is not None:
        fields["http_status"] = http_status
    _record_ai_event(context, **fields)


def resolve_ai(context: Any, project_id: str) -> dict[str, Any]:
    """云端 LLM 全篇角色消解：跨集对白 + 规则线索 → 融合建议。

    与规则解析共用建议表与采纳闭环；未配置 Key / 无对白 / 模型无有效结果都给
    可行动错误，且不在空结果时清空已有待确认建议。
    """
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")

    settings = _settings_of(context, project_id)
    if not llm_client.is_configured(settings):
        raise ValueError(
            "尚未配置大模型：请先在「模型中心」填写 API Key 与模型，再用 AI 全篇解析。"
        )

    episode_ids, per_episode, scanned = _load_dialogue(context, project_id)
    if not per_episode:
        raise ValueError("还没有已转写的对白：请先分析至少一集，再进行 AI 角色解析。")

    rule_rows = _rule_rows(episode_ids, per_episode)
    hints = {str(row["speaker_key"]): str(row["name"]) for row in rule_rows}
    user_prompt = character_llm.build_user_prompt(per_episode, rule_hints=hints)

    started = time.perf_counter()
    try:
        client = llm_client.client_for(settings, site="角色全篇解析")
        raw = client.chat_json(character_llm.SYSTEM_PROMPT, user_prompt)
    except llm_client.LlmUnavailable as exc:
        _record_ai_failure(context, started, exc)
        raise ValueError(f"大模型暂不可用，请检查模型中心配置或网络：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 —— 超时/限流/网关错误统一转可行动提示
        _record_ai_failure(context, started, exc)
        detail = " ".join(str(exc).split())[:160]
        raise ValueError(f"AI 角色解析请求失败：{detail}") from exc

    valid_keys = character_llm.valid_speaker_keys(per_episode)
    llm_rows = character_llm.parse_suggestions(raw, valid_keys)
    if not llm_rows and not rule_rows:
        _record_ai_event(
            context,
            status="empty",
            wall_s=round(max(0.0, time.perf_counter() - started), 3),
            episodes_scanned=scanned,
            error_kind="no_valid_candidates",
        )
        raise ValueError(
            "模型本次没有给出可采纳的角色名（依据不足或返回格式异常），"
            "已有待确认建议未改动，可稍后重试。"
        )

    merged = character_llm.merge_candidates(rule_rows, llm_rows)
    rows: list[dict[str, Any]] = []
    for item in merged:
        number = int(item["episode_number"])
        episode_id = episode_ids.get(number)
        if episode_id is None:  # pragma: no cover - 编号来自同一批 episodes
            continue
        rows.append({**item, "episode_id": episode_id})

    suggestions_repo.replace_pending(context.conn, project_id, rows)
    pending = suggestions_repo.list_by_project(
        context.conn, project_id, status=suggestions_repo.PENDING
    )
    _record_ai_event(
        context,
        status="ok",
        wall_s=round(max(0.0, time.perf_counter() - started), 3),
        episodes_scanned=scanned,
        llm_candidates=len(llm_rows),
        rule_candidates=len(rule_rows),
        merged_rows=len(rows),
    )
    return {
        "suggestions": pending,
        "generated": len(rows),
        "episodes_scanned": scanned,
        "llm_candidates": len(llm_rows),
        "rule_candidates": len(rule_rows),
        "sources": {
            "llm": sum(1 for row in rows if str(row.get("source")) == "llm"),
            "rule": sum(1 for row in rows if str(row.get("source")) == "rule"),
        },
    }


def list_suggestions(
    context: Any, project_id: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")
    return suggestions_repo.list_by_project(context.conn, project_id, status=status)


def _mapping_of(settings: dict[str, Any]) -> dict[str, str]:
    raw = settings.get(SPEAKER_MAPPING_KEY)
    try:
        parsed = json.loads(str(raw)) if raw else {}
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): str(value) for key, value in parsed.items() if str(value).strip()}


def _merge_warnings(
    episode_names: dict[int, dict[str, str]],
) -> list[str]:
    """同一集里两个不同标签最终同名 = 可能把两个人并成一个，必须提示但不阻断。"""
    warnings: list[str] = []
    for number in sorted(episode_names):
        by_name: dict[str, list[str]] = {}
        for label, name in episode_names[number].items():
            by_name.setdefault(name, []).append(label)
        for name, labels in sorted(by_name.items()):
            if len(labels) > 1:
                joined = "」「".join(sorted(labels))
                warnings.append(
                    f"第 {number} 集里「{joined}」都会叫「{name}」，"
                    "若他们不是同一人，请在采纳后到说话人映射里拆开。"
                )
    return warnings


def _select_targets(
    rows: list[dict[str, Any]],
    keys: list[str] | None,
    *,
    all_pending: bool,
) -> list[dict[str, Any]]:
    if all_pending:
        return [row for row in rows if row["status"] != suggestions_repo.DISMISSED]
    if not keys:
        raise ValueError("请选择要采纳的建议（keys），或显式采纳全部待确认项")
    by_key = {row["speaker_key"]: row for row in rows}
    targets: list[dict[str, Any]] = []
    missing: list[str] = []
    for raw_key in keys:
        key = str(raw_key).strip()
        row = by_key.get(key)
        if row is None:
            missing.append(key)
        else:
            targets.append(row)
    if missing:
        raise ValueError(f"建议不存在或已过期：{'、'.join(missing[:5])}")
    return targets


def adopt(
    context: Any,
    project_id: str,
    keys: list[str] | None = None,
    *,
    all_pending: bool = False,
    rebuild_bible: bool = True,
) -> dict[str, Any]:
    """采纳建议：精确写「集号|标签」映射（不按裸标签跨集扩散），随后重建故事档案。

    与手动改名同一纪律：只写集内键；跨集同一角色靠「多集映射到同一规范名」由
    档案/规划聚合，而不是假设不同集的同标签是同一人。已忽略的键被显式采纳时允许复活。
    """
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")

    rows = suggestions_repo.list_by_project(context.conn, project_id)
    targets = _select_targets(rows, keys, all_pending=all_pending)
    if not targets:
        raise ValueError("没有可采纳的建议")

    settings = projects_repo.get_settings(context.conn, project_id)
    mapping = _mapping_of(settings)

    # 每集 label -> 最终名字：以现有集号键为底，叠加本次采纳，用于同集误并检测。
    episode_names: dict[int, dict[str, str]] = {}
    for key, name in mapping.items():
        if "|" not in key:
            continue
        ep_text, label = key.split("|", 1)
        if ep_text.isdigit():
            episode_names.setdefault(int(ep_text), {})[label] = name

    overridden = 0
    adopted: list[dict[str, Any]] = []
    target_keys: list[str] = []
    for row in targets:
        number = int(row["episode_number"])
        label = str(row["label"])
        name = str(row["name"])
        key = speaker_key(number, label)
        previous = mapping.get(key)
        if previous and previous != name:
            overridden += 1
        mapping[key] = name
        episode_names.setdefault(number, {})[label] = name
        target_keys.append(str(row["speaker_key"]))
        adopted.append(
            {
                "speaker_key": key,
                "episode_number": number,
                "label": label,
                "name": name,
                "confidence": row["confidence"],
            }
        )

    projects_repo.update_settings(
        context.conn,
        project_id,
        {SPEAKER_MAPPING_KEY: json.dumps(mapping, ensure_ascii=False)},
    )
    suggestions_repo.set_status(
        context.conn, project_id, target_keys, suggestions_repo.ADOPTED
    )

    warnings = _merge_warnings(episode_names)

    bible: dict[str, Any] = {"rebuilt": False}
    if rebuild_bible:
        try:
            story_bible_flow.rebuild(context, project_id)
            bible["rebuilt"] = True
        except Exception as exc:  # 命名已落库；档案重建失败不应回滚采纳，提示稍后手动重建
            bible["error"] = str(exc)

    return {
        "ok": True,
        "adopted": adopted,
        "count": len(adopted),
        "overridden": overridden,
        "warnings": warnings,
        "bible": bible,
        "pending": suggestions_repo.list_by_project(
            context.conn, project_id, status=suggestions_repo.PENDING
        ),
    }


def dismiss(context: Any, project_id: str, keys: list[str]) -> dict[str, Any]:
    """忽略建议：只改裁决状态，不写映射。"""
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")
    if not keys:
        raise ValueError("请选择要忽略的建议（keys）")
    rows = suggestions_repo.list_by_project(context.conn, project_id)
    valid = {row["speaker_key"] for row in rows}
    target_keys = [str(key).strip() for key in keys if str(key).strip() in valid]
    if not target_keys:
        raise ValueError("没有可忽略的有效建议")
    suggestions_repo.set_status(
        context.conn, project_id, target_keys, suggestions_repo.DISMISSED
    )
    return {
        "ok": True,
        "dismissed": len(target_keys),
        "pending": suggestions_repo.list_by_project(
            context.conn, project_id, status=suggestions_repo.PENDING
        ),
    }


#: 可直接回溯到说话轮次的规则证据类型（与 character_naming 产出的 evidence.kind 对齐）。
_DIRECT_EVIDENCE_KINDS = frozenset({"self_report", "vocative_reply"})

#: AI 高置信行没有原句计数时，至少要在这么多集被同一规范名复现，才允许无人值守采纳。
_CROSS_EPISODE_MIN = 2


def _has_direct_evidence(row: dict[str, Any]) -> bool:
    """该行是否带自报/呼语应答等可回溯硬证据（规则行有计数，融合行可能带原句）。"""
    try:
        if int(row.get("self_reports") or 0) > 0:
            return True
        if int(row.get("vocative_replies") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    evidence = row.get("evidence")
    if not isinstance(evidence, list):
        return False
    return any(
        isinstance(item, dict) and str(item.get("kind") or "") in _DIRECT_EVIDENCE_KINDS
        for item in evidence
    )


def _auto_adoptable_keys(
    rows: list[dict[str, Any]], mapping: dict[str, str]
) -> tuple[list[str], list[str]]:
    """从待确认建议里挑可自动采纳的键，返回 ``(采纳键, 被歧义闸挡住的键)``。

    自动命名直接进配音/规划映射，误绑代价高于多点一次确认，因此放行条件刻意保守：

    - **high 置信且有支撑**：规则高置信自带自报/呼语原句；AI 高置信还必须在至少
      ``_CROSS_EPISODE_MIN`` 集复现同一规范名，或该名字已在其他集被采纳（人工/自动
      映射锚点）。单集一次性 AI 猜测仍留人工，避免模型一错就把反派台词安到主角身上。
    - **不覆盖已有异名**：该集号键已有名字（自报或人工）且与建议不同，留待裁决。
    - **同集一名对一标签**：同一集里某个名字若对应两个不同标签（含中置信候选；可能是
      声纹把一个人拆成两簇，也可能是把两个人并成一名），不自动合并，整组留人工。

    不满足证据/复现门槛的行只是“不自动采纳”，不计入 blocked；blocked 专指本可采纳
    但被同集归属歧义挡住的键。
    """
    scoped_name: dict[tuple[int, str], str] = {}
    owners: dict[tuple[int, str], set[str]] = {}
    mapped_names: set[str] = set()
    for key, value in mapping.items():
        if "|" not in key or not str(value).strip():
            continue
        episode_text, label = key.split("|", 1)
        if not episode_text.isdigit():
            continue
        episode_number = int(episode_text)
        name = str(value).strip()
        scoped_name[(episode_number, label)] = name
        owners.setdefault((episode_number, name), set()).add(label)
        mapped_names.add(name)

    pending: list[dict[str, Any]] = []
    high_name_episodes: dict[str, set[int]] = {}
    for raw_row in rows:
        if str(raw_row.get("status") or suggestions_repo.PENDING) != suggestions_repo.PENDING:
            continue
        name = str(raw_row.get("name") or "").strip()
        if not name:
            continue
        row = dict(raw_row)
        row["name"] = name
        episode_number = int(row["episode_number"])
        pending.append(row)
        # 任何置信档的同名多标签都构成归属歧义信号，先全部计入 owners。
        owners.setdefault((episode_number, name), set()).add(str(row["label"]))
        if str(row.get("confidence") or "") == "high":
            high_name_episodes.setdefault(name, set()).add(episode_number)

    eligible: list[dict[str, Any]] = []
    for row in pending:
        if str(row.get("confidence") or "") != "high":
            continue
        episode_number = int(row["episode_number"])
        label = str(row["label"])
        name = row["name"]
        current = scoped_name.get((episode_number, label))
        if current and current != name:
            continue

        source = str(row.get("source") or "rule")
        if source == "llm" and not _has_direct_evidence(row):
            recurring = len(high_name_episodes.get(name, set())) >= _CROSS_EPISODE_MIN
            anchored = name in mapped_names
            if not recurring and not anchored:
                continue

        eligible.append(row)

    chosen: list[str] = []
    blocked: list[str] = []
    for row in eligible:
        episode_number = int(row["episode_number"])
        name = row["name"]
        if len(owners.get((episode_number, name), set())) == 1:
            chosen.append(str(row["speaker_key"]))
        else:
            blocked.append(str(row["speaker_key"]))
    return chosen, blocked


def auto_settle(
    context: Any,
    project_id: str,
    *,
    run_ai: bool = True,
) -> dict[str, Any]:
    """分析批次收尾的自动命名：规则扫描 → 可选 AI 消解 → 过闸高置信行自动采纳。

    自动采纳门槛见 :func:`_auto_adoptable_keys`：规则硬证据，或跨集复现/已有映射
    锚点的 AI 高置信行；同集归属歧义与异名覆盖仍留人工。任何一步都不把异常抛给
    分析主流程（调用方另有兜底 try）；AI 未配置/失败只改变 ``ai`` 状态，规则建议与
    自动采纳照常完成。采纳复用 :func:`adopt`，因此写映射、置采纳态、重建故事档案与
    手动采纳完全同一条路径。
    """
    if projects_repo.get(context.conn, project_id) is None:
        raise ValueError(f"项目不存在：{project_id}")

    rule_result = resolve(context, project_id)
    scanned = int(rule_result.get("episodes_scanned") or 0)

    ai_status = "off"
    ai_error = ""
    if run_ai:
        if scanned == 0:
            ai_status = "no_dialogue"
        else:
            settings = _settings_of(context, project_id)
            if not llm_client.is_configured(settings):
                ai_status = "unconfigured"
            else:
                try:
                    resolve_ai(context, project_id)
                    ai_status = "ok"
                except Exception as exc:  # noqa: BLE001 - 云端增强失败不拖垮本地命名
                    ai_status = "failed"
                    ai_error = " ".join(str(exc).split())[:160]

    pending = suggestions_repo.list_by_project(
        context.conn, project_id, status=suggestions_repo.PENDING
    )
    mapping = _mapping_of(projects_repo.get_settings(context.conn, project_id))
    keys, blocked = _auto_adoptable_keys(pending, mapping)

    adopted = 0
    warnings: list[str] = []
    bible_rebuilt = False
    if keys:
        outcome = adopt(context, project_id, keys=keys, rebuild_bible=True)
        adopted = int(outcome.get("count") or 0)
        warnings = list(outcome.get("warnings") or [])
        bible_rebuilt = bool((outcome.get("bible") or {}).get("rebuilt"))

    return {
        "episodes_scanned": scanned,
        "pending": len(pending),
        "auto_adopted": adopted,
        "blocked": len(blocked),
        "adopted_keys": keys,
        "ai": ai_status,
        "ai_error": ai_error,
        "warnings": warnings,
        "bible_rebuilt": bible_rebuilt,
    }
