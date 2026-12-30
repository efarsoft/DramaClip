"""narration 命名空间：规划（plan_variants / list_plans / get_plan）与风格清单。
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext, llm_trace_dir
from dramaclip.engines import llm_trace
from dramaclip.engines.narration import (
    angles,
    copy_audit,
    feasibility,
    mode_recommend,
    mode_templates,
    quality_gate,
    variant_scoring,
)
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration import promo_task as promo_task_rules
from dramaclip.engines.narration import styles as styles_lib
from dramaclip.engines.narration.conversion import advisories, blockers
from dramaclip.engines.narration.mode_vocab import (  # noqa: F401 - 两个集合供测试经 narration_api 直读
    _NO_TTS_MODES,
    SUPPORTED_MODES,
    expected_copy_source,
)
from dramaclip.engines.narration.models import PlanData, RawClipOptions
from dramaclip.engines.narration.plan_inputs import scene_cuts_of
from dramaclip.engines.semantic.llm_client import LlmUnavailable, client_or_none
from dramaclip.flows.plan_runner import _effective_settings, _run_plan_variants
from dramaclip.infra import config
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_NO_ANALYSIS = -32301
_ERR_MODE_UNSUPPORTED = -32302
_ERR_VARIANTS_OUT_OF_RANGE = -32303
_ERR_PLAN_NOT_FOUND = -32304
_ERR_LLM = -32305
_ERR_TASK_UNSUPPORTED = -32306
_ERR_CTA_INVALID = -32307
_ERR_EPISODE_INVALID = -32308
_ERR_RAW_OPTIONS_INVALID = -32309
_ERR_EVIDENCE_INVALID = -32312
_ERR_PLAN_NOT_RENDERABLE = -32407

# 界面 K 选择器的上限。再往上选题 prompt 会退化成让模型凑数，
# 而凑出来的角度正是重叠度量要拦的东西——不如在这里就拦掉。
_MAX_VARIANTS = 8


def register(router: Router, context: AppContext) -> None:
    from dramaclip.api import draft_audio as draft_audio_api  # 同命名空间，实现在独立模块

    router.register(
        "narration.draft_audio", lambda params: draft_audio_api.draft_audio(context, params)
    )
    router.register("narration.plan_variants", lambda params: plan_variants(context, params))
    router.register("narration.list_plans", lambda params: list_plans(context, params))
    router.register(
        "narration.pending_review", lambda _params: pending_review(context)
    )
    router.register("narration.get_plan", lambda params: get_plan(context, params))
    router.register("narration.list_styles", lambda _params: list_styles(context))
    router.register("narration.recommend_modes", lambda params: recommend_modes(context, params))
    router.register("narration.llm_traces", lambda params: llm_traces(context, params))
    router.register("narration.plan_trace", lambda params: plan_trace(context, params))
    router.register("narration.generate_titles", lambda params: generate_titles(context, params))
    router.register("narration.update_titles", lambda params: update_titles(context, params))
    router.register("narration.publish_pack", lambda params: publish_pack(context, params))
    router.register("narration.set_cta", lambda params: set_cta(context, params))


def list_plans(context: AppContext, params: dict[str, Any]) -> list[dict[str, Any]]:
    """项目方案列表；给了 batch_id 就只取那一组（阶段③ 按组显示）。

    B10 软排序：有分数的方案按 score_total 降序（平局按 variant_index 确定性），
    全无分数时 `rank_variants` 原样返回——顺序与评分上线前逐字节一致。
    排序只动列表顺序，不动任何行的字段，更不动 grade。
    """
    project_id = str(params.get("project_id", ""))
    batch_id = params.get("batch_id")
    if batch_id is not None:
        rows = plans_repo.list_by_batch(context.conn, project_id, str(batch_id))
    else:
        rows = plans_repo.list_by_project(context.conn, project_id)
    return variant_scoring.rank_variants([_annotate_gate(row, context) for row in rows])


def pending_review(context: AppContext) -> dict[str, Any]:
    """待审查方案总数（工作台 KPI）：各剧最新一批方案中还没提交过渲染的条数。

    语义见 plans_repo.pending_review_count 顶部注释；返回包一层对象便于后续
    附带 per-project 明细而不破协议。
    """
    return {"count": plans_repo.pending_review_count(context.conn)}


def _annotate_gate(
    row: dict[str, Any], context: AppContext | None = None
) -> dict[str, Any]:
    """给方案卡补上文案来源判据与过不了门禁的原因；不改落库 status。

    「是否降级」是界面拿 copy_source 与 copy_source_expected 拼出来的判读——这里
    只原样陈述两键，不塞布尔结论（2026-10-16 规格 §1.1）。

    `feasibility`：规划期可播性预检（估算时长 vs 候选画面，见
    engines/narration/feasibility.py）。读时纯计算、只提示不阻断出片；旧库行
    与无可计算候选池的模式返回 status=unknown，界面不展示。
    """
    annotated = dict(row)
    try:
        plan = PlanData.model_validate(row["plan_data"])
    except (TypeError, ValueError):
        annotated["block_reason"] = "方案数据损坏"
        return annotated
    annotated["copy_source"] = plan.planner
    annotated["copy_source_expected"] = expected_copy_source(plan.mode)
    if not annotated.get("defects"):
        # 旧库行（0.2.6 之前落库的）没有 defects_json：读时按同一份审查器补算，
        # 别让界面去猜。补算不落库，只在这次载荷里带上。
        annotated["defects"] = copy_audit.review_plan_copy(plan)
    visible_defects = quality_gate.reconcile_read_defects(
        plan, list(annotated.get("defects") or [])
    )
    annotated["defects"] = visible_defects
    if isinstance(annotated.get("plan_data"), dict):
        annotated["plan_data"]["defects"] = visible_defects
    if context is not None:
        try:
            ids = sorted(
                {segment.episode_id for segment in plan.timeline}
                | {candidate.episode_id for candidate in plan.scene_pool}
            )
            durations = {
                str(episode["id"]): float(episode["duration"] or 0.0)
                for episode in episodes_repo.list_by_ids(context.conn, ids)
            }
            annotated["feasibility"] = feasibility.precheck_plan(plan, durations)
        except Exception:  # noqa: BLE001 - 预检是提示层，不能拖垮方案列表/详情
            annotated["feasibility"] = {
                "status": "unknown",
                "slots": [],
                "note": "可播性预检跳过",
            }
    # T0-5：block_reason 只承载渲不出来的硬 blocker（前端据此禁用勾选）；
    # 开场偏短/违禁 CTA 等软提醒走 advisories，仅打标、不挡选择与导出。
    gate_blockers = blockers(plan)
    if gate_blockers:
        annotated["block_reason"] = gate_blockers[0]
    gate_warnings = advisories(plan)
    if gate_warnings:
        # 仅在非空时挂键：无提醒的方案行与历史响应逐键一致（快照/旧前端无感知）。
        annotated["advisories"] = gate_warnings
    # 质量门三态：从该行自己的 defects 派生；旧行无质量行按 pass，不补算。
    row_defects = annotated.get("defects")
    annotated["quality_state"] = quality_gate.state_of_defects(row_defects)
    annotated["quality_reasons"] = quality_gate.reasons_of(row_defects)
    annotated["quality_issues"] = quality_gate.issues_of(row_defects)
    # 分数签名与当前文案对不上 → 分数是旧稿的（score_stale）。
    # 只在非空时挂键：无签名的旧行与旧响应逐键一致。
    score_dims = annotated.get("score_dims")
    sig = score_dims.get("_text_sig") if isinstance(score_dims, dict) else None
    if isinstance(sig, str) and sig:
        annotated["score_stale"] = sig != quality_gate.text_signature(plan)
    annotated["increment"] = annotated.get("increment")
    return annotated


def generate_titles(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """LLM 生成候选标题并落库（导出时自动补；也可手动再生成）。"""
    from dramaclip.engines.narration import titles as titles_engine
    from dramaclip.engines.vision.runtime import hook_label

    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    plan_data = (
        json.loads(row["plan_data"])
        if isinstance(row["plan_data"], str)
        else row["plan_data"]
    )
    project_row = projects_repo.get(context.conn, str(row["project_id"]))
    drama_name = str(project_row["name"]) if project_row is not None else ""
    episode_span = "、".join(str(e) for e in (row["episode_ids"] or []))
    brief = (
        f"剧名：{drama_name}\n"
        f"取材角度：{row['angle'] or '全剧高光'}\n"
        f"取材集：第 {episode_span} 集"
    )
    # 标题视觉维度（T2 VL 主线）：从涉及集的 visual_track 收 watch_score 最高的
    # 前 5 帧画面描述，注入标题 prompt——标题可以具体到画面，不再纯文字抽象悬念。
    visual_hooks: list[str] = []
    scored: list[tuple[int, str]] = []
    # 逐窗台词摘录（v0.2.5 7.1）：标题从窗口实际内容长出来，不再只按取材角度猜。
    asr_by_episode: dict[str, Any] = {}
    for eid in sorted({str(seg.get("episode_id") or "") for seg in plan_data.get("timeline", [])}):
        if not eid:
            continue
        rec = analysis_repo.get(context.conn, eid)
        if rec is None:
            continue
        asr_by_episode[eid] = narration_pipeline.parse_asr_segments(
            str(rec.get("asr_segments") or "")
        )
        if not rec.get("visual_track"):
            continue
        try:
            vt = json.loads(str(rec["visual_track"]))
        except (json.JSONDecodeError, TypeError):
            continue
        for frame in vt.get("frames") or []:
            try:
                w = int(frame.get("watch_score") or 0)
            except (TypeError, ValueError):
                continue
            desc = " ".join(
                str(frame.get(k) or "").strip()
                for k in ("action", "mood")
                if str(frame.get(k) or "").strip()
            )
            if w > 0 and desc:
                scored.append((w, desc + hook_label(frame)))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    visual_hooks = [f"{desc}" for _w, desc in scored[:5]]
    # 逐窗台词摘录：每窗切本窗内台词（截 120 字防 prompt 膨胀），cap 12 窗
    episode_number_of: dict[str, str] = {}
    for seg in plan_data.get("timeline", []):
        eid = str(seg.get("episode_id") or "")
        if not eid or eid in episode_number_of:
            continue
        ep_row = episodes_repo.get(context.conn, eid)
        episode_number_of[eid] = str(ep_row["episode_number"]) if ep_row is not None else "?"
    window_excerpts: list[str] = []
    for seg in plan_data.get("timeline", []):
        eid = str(seg.get("episode_id") or "")
        if not eid:
            continue
        inside = [
            line.text.strip()
            for line in asr_by_episode.get(eid, [])
            if line.text.strip() and line.start < float(seg.get("end") or 0) - 1e-6
            and line.end > float(seg.get("start") or 0) + 1e-6
        ]
        if not inside:
            continue
        text = "／".join(inside)[:120]
        number = episode_number_of.get(eid, "?")
        start_s = float(seg.get("start") or 0)
        end_s = float(seg.get("end") or 0)
        window_excerpts.append(f"第{number}集 {start_s:.1f}-{end_s:.1f}s：{text}")
        if len(window_excerpts) >= 12:
            break
    try:
        result = titles_engine.generate(
            plan_data,
            context.settings,
            trace_path=llm_trace_dir(context) / f"llm_titles_{plan_id}.json",
            project_brief=brief,
            visual_hooks=visual_hooks or None,
            window_excerpts=window_excerpts or None,
        )
    except LlmUnavailable as exc:
        raise RpcDomainError(_ERR_LLM, str(exc)) from exc
    except ValueError as exc:
        raise RpcDomainError(_ERR_LLM, str(exc)) from exc
    plans_repo.set_titles(context.conn, plan_id, json.dumps(result["titles"], ensure_ascii=False))
    plans_repo.set_publish_meta(
        context.conn,
        plan_id,
        json.dumps(
            {
                "caption": result["caption"],
                "tags": result["tags"],
                "cta_id": (row.get("publish_meta") or {}).get("cta_id"),
            },
            ensure_ascii=False,
        ),
    )
    return {
        "titles": result["titles"],
        "caption": result["caption"],
        "tags": result["tags"],
    }


def _project_cta_default(context: AppContext, project_id: str) -> str | None:
    """剧级默认话术（``publish.cta_id``）：仅当值命中 CTA 变体才采用，脏值当未设。

    项目级键只活在 ``projects.settings``，不经 ``_effective_settings`` 混进全局设置：
    混进去会被设置键守卫当成「读了一个没登记的全局键」，也和热词等项目级键的读法
    不一致。
    """
    from dramaclip.engines.narration import publish_pack as pack_engine

    stored = projects_repo.get_settings(context.conn, project_id).get("publish.cta_id")
    value = str(stored or "").strip()
    return value if value in pack_engine.CTA_VARIANTS else None


def publish_pack(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """逐平台发布包（只读）：标题/文案/标签与详情页同一份库快照。

    附发布前自查清单（五动作，授权/挂载/标题封面恒为人工项，剧名层与话题组
    依当前配置如实判满足）——见 engines.narration.publish_pack.build_checklist。
    """
    from dramaclip.engines.narration import publish_pack as pack_engine

    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    meta = row.get("publish_meta") or {}
    project_id = str(row["project_id"])
    settings = _effective_settings(context, project_id)
    # CTA 是变现话术（剧的业务属性）：方案没逐条选过时，回退到该剧的默认话术。
    cta_id = meta.get("cta_id") or _project_cta_default(context, project_id)
    pack = pack_engine.build_pack(
        row.get("titles") or [],
        meta.get("caption"),
        meta.get("tags") or [],
        cta_id,
    )
    project_row = projects_repo.get(context.conn, str(row["project_id"]))
    drama_name = str(project_row["name"]) if project_row is not None else ""
    checklist = pack_engine.build_checklist(
        pack,
        drama_name=drama_name,
        drama_name_layer_enabled=config.get_bool(settings, "export.drama_name_layer"),
    )
    return {**pack, "checklist": checklist}


def set_cta(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """话术选择：用户显式自选，合并写 publish_meta，不覆盖标题物料。"""
    from dramaclip.engines.narration import publish_pack as pack_engine

    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    raw = params.get("cta_id")
    cta_id = None if raw in (None, "") else str(raw)
    if cta_id is not None and cta_id not in pack_engine.CTA_VARIANTS:
        raise RpcDomainError(
            _ERR_CTA_INVALID,
            f"cta_id 必须是 {'/'.join(pack_engine.CTA_VARIANTS)} 之一或 null",
        )
    meta = dict(row.get("publish_meta") or {})
    meta["cta_id"] = cta_id
    plans_repo.set_publish_meta(context.conn, plan_id, json.dumps(meta, ensure_ascii=False))
    return {"ok": True, "cta_id": cta_id}


def update_titles(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """保存候选标题（整表替换：文本/采用标记由详情页编辑后提交）。"""
    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    titles = params.get("titles")
    if not isinstance(titles, list) or not all(
        isinstance(t, dict) and isinstance(t.get("text"), str) and t["text"].strip()
        for t in titles
    ):
        raise RpcDomainError(_ERR_PLAN_NOT_RENDERABLE, "titles 格式无效")
    cleaned = [
        {"text": str(t["text"]).strip(), "selected": bool(t.get("selected"))}
        for t in titles
    ]
    plans_repo.set_titles(context.conn, plan_id, json.dumps(cleaned, ensure_ascii=False))
    return {"titles": cleaned}



def get_plan(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """单条方案详情 + 成本账（规格 §5 #18 阶段③ 详情、#33 成品库跳回方案）。
    """
    plan_id = str(params.get("plan_id", ""))
    row = plans_repo.get(context.conn, plan_id)
    if row is None:
        raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
    return {"plan": _annotate_gate(row, context), "cost": plan_cost(row)}


def plan_cost(row: dict[str, Any]) -> dict[str, int]:
    """一条方案的成本账（规格 §4.4 成本预估卡的数据源）。"""
    try:
        plan = PlanData.model_validate(row["plan_data"])
    except (TypeError, ValueError):
        # 坏方案的成本不可解释；返回零账避免详情 500，不可渲染原因由 block_reason 表达。
        return {"copy_llm_calls": 0, "tts_calls": 0}
    voiced = len(plan.narration_texts)
    return {"copy_llm_calls": 1 if voiced else 0, "tts_calls": voiced}


def list_styles(context: AppContext, _params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return styles_lib.list_styles()


def plan_variants(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """阶段③：为选中模式各产出 K 条方案，只规划不渲染（规格 §6 的拆分）。
    """
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    modes = [str(mode) for mode in params.get("modes", [])]
    settings = _effective_settings(context, project_id)
    # 可选卡 = 内置八张 + 内置出片模板卡 + 未归档的变体：模板 id 与内置 id 走同一张受理口，
    # 归到基础模式是规划链的事（plan_runner 入口统一解析）。
    invalid = [mode for mode in modes if mode not in mode_templates.card_ids(settings)]
    if invalid:
        raise RpcDomainError(_ERR_MODE_UNSUPPORTED, f"模式暂未支持: {', '.join(invalid)}")
    if not modes:
        raise RpcDomainError(_ERR_MODE_UNSUPPORTED, "至少选择一个模式")
    promo_tasks = _promo_tasks_of(params)
    raw_options = _raw_options_of(params)
    all_episodes = episodes_repo.list_by_project(context.conn, project_id)
    requested_episode_ids = _requested_episode_ids(params)
    selected_episodes = _select_plan_episodes(all_episodes, requested_episode_ids)
    if not selected_episodes:
        raise RpcDomainError(_ERR_NO_ANALYSIS, "没有已完成分析的集，请先运行智能分析")

    raw_k = params.get("k")
    k = (
        config.get_int(settings, "narration.variants_per_mode")
        if raw_k is None
        else int(raw_k)
    )
    if not 1 <= k <= _MAX_VARIANTS:
        raise RpcDomainError(
            _ERR_VARIANTS_OUT_OF_RANGE,
            f"方案数 K 必须在 1~{_MAX_VARIANTS} 之间，实得 {k}",
        )
    exclude_plan_ids = [str(item) for item in params.get("exclude_plan_ids", [])]
    excluded_angles = _excluded_angle_names(context, exclude_plan_ids)
    try:
        evidence_override = angles.normalize_evidence_override(params.get("evidence"))
    except ValueError as exc:
        raise RpcDomainError(_ERR_EVIDENCE_INVALID, str(exc)) from exc

    job_id = context.job_store.create("narration", ref_id=project_id)
    # 提交规格随项目设置持久化：页面重进/重启后，规划队列据此还原「模式×条数」骨架
    projects_repo.update_settings(
        context.conn,
        project_id,
        {
            "last_plan_batch": {
                "batch_id": job_id,
                "modes": list(modes),
                "k": int(k),
                # 一剧三版可多选：promo_tasks 是权威形状；promo_task 留给旧版页面恢复
                "promo_tasks": list(promo_tasks),
                "promo_task": promo_tasks[0] if promo_tasks else "",
                # None=全部已分析集（旧批次/默认）；列表=用户显式限定的取材范围。
                "episode_ids": requested_episode_ids,
                # 纯原片软时长、跨集/单集偏好与历史避重开关；其他模式忽略。
                "raw_options": raw_options,
            }
        },
    )
    cancel_event = threading.Event()
    context.cancel_events[job_id] = cancel_event
    try:
        context.executor.submit(
            context.notifier.tracked(
                job_id,
                _run_plan_variants,
                context,
                job_id,
                project_id,
                selected_episodes,
                modes,
                k,
                excluded_angles,
                bool(exclude_plan_ids),
                cancel_event,
                promo_tasks,
                raw_options,
                evidence_override,
            )
        )
    except BaseException as exc:
        context.cancel_events.pop(job_id, None)
        with contextlib.suppress(Exception):
            context.job_store.mark_failed(job_id, f"规划任务投递失败: {exc}")
        raise
    return {"job_id": job_id, "k": k, "batch_id": job_id}


def _requested_episode_ids(params: dict[str, Any]) -> list[str] | None:
    """解析显式取材集；缺省/null 表示不限制，沿用全部已完成集。"""
    if "episode_ids" not in params or params.get("episode_ids") is None:
        return None
    raw = params.get("episode_ids")
    if not isinstance(raw, list):
        raise RpcDomainError(_ERR_EPISODE_INVALID, "episode_ids 必须是数组")
    if any(not isinstance(item, str) or not item.strip() for item in raw):
        raise RpcDomainError(_ERR_EPISODE_INVALID, "episode_ids 包含无效集 ID")
    return [str(item) for item in raw]


def _select_plan_episodes(
    all_episodes: list[dict[str, Any]], requested_ids: list[str] | None
) -> list[dict[str, Any]]:
    """按项目集顺序返回可取材集，并在受理期拒绝越权/未分析/空选择。

    顺序不跟随前端勾选数组：时间轴、连续集判断和集号展示都依赖项目内的规范集序。
    """
    if requested_ids is None:
        return [episode for episode in all_episodes if episode["status"] == "done"]

    if not requested_ids:
        raise RpcDomainError(_ERR_EPISODE_INVALID, "请至少选择一集作为取材范围")

    by_id = {str(episode["id"]): episode for episode in all_episodes}
    unknown = [episode_id for episode_id in requested_ids if episode_id not in by_id]
    if unknown:
        raise RpcDomainError(_ERR_EPISODE_INVALID, "取材范围包含不属于当前项目的集")

    unique_ids = list(dict.fromkeys(requested_ids))
    pending = [
        str(by_id[episode_id].get("episode_number") or episode_id)
        for episode_id in unique_ids
        if by_id[episode_id]["status"] != "done"
    ]
    if pending:
        shown = "、".join(pending[:10])
        suffix = "…" if len(pending) > 10 else ""
        raise RpcDomainError(
            _ERR_EPISODE_INVALID,
            f"所选集尚未完成分析，不能取材：{shown}{suffix}",
        )

    selected = set(unique_ids)
    return [episode for episode in all_episodes if str(episode["id"]) in selected]


def _promo_tasks_of(params: dict[str, Any]) -> list[str]:
    """一剧三版的目标可多选：promo_tasks 优先，旧版单值 promo_task 兼容；空=不注入。
    """
    raw = params.get("promo_tasks")
    if raw is None:
        single = str(params.get("promo_task") or "").strip()
        raw_list = [single] if single else []
    elif isinstance(raw, list):
        raw_list = [str(item).strip() for item in raw]
    else:
        raise RpcDomainError(_ERR_TASK_UNSUPPORTED, "promo_tasks 必须是数组")
    tasks = [task for task in raw_list if task]
    invalid = [task for task in tasks if task not in promo_task_rules.TASK_IDS]
    if invalid:
        raise RpcDomainError(
            _ERR_TASK_UNSUPPORTED,
            f"交付物形态暂未支持: {', '.join(invalid)}"
            f"（只支持 {'/'.join(promo_task_rules.TASK_IDS)}）",
        )
    # 去重但保留用户点击顺序：方案列表按目标顺序排，页面不用再排一次
    return list(dict.fromkeys(tasks))


def _raw_options_of(params: dict[str, Any]) -> dict[str, Any]:
    """解析纯原片生成偏好；缺省值与 RawClipOptions 保持单一口径。"""
    options = RawClipOptions()
    if "raw_options" not in params or params.get("raw_options") is None:
        return options.model_dump()

    raw = params.get("raw_options")
    if not isinstance(raw, dict):
        raise RpcDomainError(_ERR_RAW_OPTIONS_INVALID, "raw_options 必须是对象")

    target = raw.get("target_duration_s")
    if target is not None:
        if isinstance(target, bool) or not isinstance(target, (int, float)):
            raise RpcDomainError(_ERR_RAW_OPTIONS_INVALID, "目标时长必须是数字秒数")
        if not 5 <= float(target) <= 1800 or not float(target).is_integer():
            raise RpcDomainError(
                _ERR_RAW_OPTIONS_INVALID, "目标时长需是 5~1800 秒之间的整数"
            )
        options.target_duration_s = int(target)

    source_mode = raw.get("source_mode", "auto")
    if source_mode not in {"auto", "cross", "single"}:
        raise RpcDomainError(
            _ERR_RAW_OPTIONS_INVALID, "取材方式只支持 auto/cross/single"
        )
    options.source_mode = source_mode

    avoid_history = raw.get("avoid_history", True)
    if not isinstance(avoid_history, bool):
        raise RpcDomainError(_ERR_RAW_OPTIONS_INVALID, "历史避重开关必须是布尔值")
    options.avoid_history = avoid_history
    return options.model_dump()


def _excluded_angle_names(context: AppContext, exclude_plan_ids: list[str]) -> list[str]:
    """重掷此条：把被替换方案的角度名交给选题，别再提同一个卖点。
    """
    names: list[str] = []
    for plan_id in exclude_plan_ids:
        row = plans_repo.get(context.conn, plan_id)
        if row is None:
            raise RpcDomainError(_ERR_PLAN_NOT_FOUND, f"编排方案不存在: {plan_id}")
        if row["angle"]:
            names.append(str(row["angle"]))
    return names


def _scene_cuts_for(context: AppContext, plan: PlanData) -> dict[str, list[float]]:
    """按方案涉及的集收镜头切点表（结构层音画同步：实测重排后段界回吸切点）。

    缺分析记录/坏 scene_data 的集空表——吸附是增强不是义务，与编排层同款分档
    语义（缺切点原值返回），不为它付「出不了片」的代价。
    """
    cuts: dict[str, list[float]] = {}
    for episode_id in sorted({str(seg.episode_id) for seg in plan.timeline}):
        record = analysis_repo.get(context.conn, episode_id)
        if record is not None:
            cuts[episode_id] = scene_cuts_of(record.get("scene_data"))
    return cuts


def _dialogue_spans_for(
    context: AppContext, plan: PlanData
) -> dict[str, list[tuple[float, float]]]:
    """按方案涉及的集收台词句区间（渲染期挪窗后的句界回吸，与切点吸附同管道）。"""
    spans: dict[str, list[tuple[float, float]]] = {}
    for episode_id in sorted({str(seg.episode_id) for seg in plan.timeline}):
        record = analysis_repo.get(context.conn, episode_id)
        if record is None:
            continue
        segs = narration_pipeline.parse_asr_segments(str(record.get("asr_segments") or ""))
        spans[episode_id] = [(float(a.start), float(a.end)) for a in segs]
    return spans


def _fit_rewriter(settings: dict[str, str]) -> Callable[[str, int], str | None] | None:
    """装不下画面空隙时的定向收短出口（业主裁决 2026-10-26：重新选取而非判失败）。

    LLM 未配置返回 None——回填侧收到 None 就跳过重写直接走弃段留痕，配音链路
    不因 LLM 缺席而阻断。回调内异常由回填侧逐段兜住（留痕后回退弃段），这里不吞。
    """
    client = client_or_none(settings)
    if client is None:
        return None

    def rewrite(text: str, target_chars: int) -> str | None:
        system = (
            "你是短剧解说编剧。把给定的解说段收短到指定字数以内，"
            '只输出 JSON：{"text": "成稿正文"}。'
            "数字一律写中文；禁元叙述（「画面里」「镜头」「素材」「第X集」一个不许有）。"
        )
        user = (
            f"收短到不超过 {target_chars} 字：保留悬念与主要信息，删形容词、"
            "重复与次要细节，不得新增剧情，不得改口吻。\n"
            f"原文：{text}"
        )
        llm_trace.set_prompt_key("narration.fit_rewrite")
        result = client.chat_json(system, user)
        if not (isinstance(result, dict) and str(result.get("text") or "").strip()):
            # 带格式强化重问一次：收短是保段最后一道闸，格式手滑不该直接升级成弃段。
            result = client.chat_json(
                system + "只输出 JSON 对象，不要任何多余文字、不要代码围栏。", user
            )
        if isinstance(result, dict):
            new_text = str(result.get("text") or "").strip()
            return new_text or None
        return None

    return rewrite


def _voice(
    context: AppContext,
    plan: PlanData,
    settings: dict[str, str],
    source_durations: dict[str, float],
    on_progress: Callable[[int, int], None] | None = None,
    on_eta: Callable[[float | None], None] | None = None,
    cancel: threading.Event | None = None,
    profile: dict[str, Any] | None = None,
) -> PlanData:
    """出片前配音出口：规划阶段不调用。负责给出 tts 目录与 models 目录。

    `source_durations`（{集 id: 源片秒数}）交给回填做越界判定——回填会把段尾改成
    `start + 实测音频时长`，跑出源长的窗口 ffmpeg 不报错、只把旁白截掉（业主立案③的
    另一半，判据见 `pipeline._assert_within_source`）。缺键由 pipeline 判失败，
    这里不兜底：拿不到源长就等于无法证明这条片子不会被截断。
    `on_progress`（已完成段数, 总段数）透传给合成循环——TTS 是导出耗时大头，
    恒 0% 会被当成卡死（业主实测反馈）。
    `profile` 是项目绑定的音色卡（None=未绑，走旧三级回退）：试听与出片都从这里
    取同一把嗓子，界面上「听到的就是会用的」才有依据。
    """
    return narration_pipeline.synthesize_narration_texts(
        plan,
        settings,
        context.work_dir / "tts",
        context.data_dir / "models",
        source_durations=source_durations,
        log=context.notifier.log,
        on_progress=on_progress,
        on_eta=on_eta,
        data_dir=context.data_dir,
        rewrite_for_fit=_fit_rewriter(settings),
        scene_cuts=_scene_cuts_for(context, plan),
        dialogue_spans=_dialogue_spans_for(context, plan),
        cancel=cancel,
        profile=profile,
    )


def recommend_modes(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """AI 模式推荐（阶段①）：按题材与高光推 3 个模式，随项目缓存可重算。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    refresh = bool(params.get("refresh"))
    # DB 读写在 api 层：引擎侧只收数据（mode_recommend 不 import repos，2026-11-28 解耦）
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    analysis_by_id = {
        str(ep["id"]): analysis_repo.get(context.conn, str(ep["id"])) for ep in episodes
    }
    cache_raw = projects_repo.get_settings(context.conn, project_id).get(mode_recommend.CACHE_KEY)
    result, cache_payload = mode_recommend.recommend(
        cache_raw, episodes, analysis_by_id, context.settings, refresh=refresh
    )
    if cache_payload is not None:
        projects_repo.update_settings(
            context.conn, project_id, {mode_recommend.CACHE_KEY: cache_payload}
        )
    return {"modes": result["modes"]}


def llm_traces(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """最近的 LLM 往返留痕清单（规划队列的「LLM 往返」入口数据源）。"""
    trace_dir = llm_trace_dir(context)
    if trace_dir is None or not trace_dir.is_dir():
        return {"traces": []}
    limit = min(int(params.get("limit") or 30), 100)
    files = sorted(trace_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    return {
        "traces": [
            {"name": f.name, "size": f.stat().st_size, "mtime": int(f.stat().st_mtime * 1000)}
            for f in files
        ]
    }


def plan_trace(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """读一份 LLM 往返留痕原文（system/user/attempts 全量）。"""
    name = Path(str(params.get("name", ""))).name  # basename 化：路径穿越在此终结
    trace_dir = llm_trace_dir(context)
    path = trace_dir / name if trace_dir is not None else None
    if path is None or path.suffix != ".json" or not path.is_file():
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"往返记录不存在：{name}")
    return {"name": name, "content": path.read_text(encoding="utf-8", errors="replace")}
