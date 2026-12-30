"""方案产出的编排执行体：选题变体构建与重叠裁决 + 两块软质检。

自 api/narration_plans.py 逐字下沉（2026-11-26 工程债 ② 分批，语义零变化）：
都不碰 RPC/落方案主流程。模式词汇表的家在
engines/narration/mode_vocab.py（flows 与 api 同向引入，不再有惰性避循环）；
真名映射的存放键是强项目归属数据，随本模块（装配时消费）走。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines import llm_trace
from dramaclip.engines.analysis import hotwords as hotwords_engine
from dramaclip.engines.analysis.dialogue_windows import timed_spans_from_json
from dramaclip.engines.narration import (
    angle_evidence,
    angles,
    casting,
    copywriter,
    overlap,
    quality_gate,
    quality_score_feedback,
    script_driver,
    style_seed,
    variant_scoring,
)
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration import (
    styles as styles_lib,
)
from dramaclip.engines.narration.casting import EpisodeScene, MaterialByEpisode
from dramaclip.engines.narration.conversion import grade
from dramaclip.engines.narration.long_story import (
    WINDOW_MIN as _BINGE_WINDOW_MIN,
)
from dramaclip.engines.narration.long_story import (
    binge_windows as _binge_windows,
)
from dramaclip.engines.narration.long_story import (
    window_width as _binge_window_width,
)
from dramaclip.engines.narration.mode_vocab import (
    _NARRATION_MODES,
    _NO_TTS_MODES,
    _SCRIPT_DRIVEN_MODES,
)
from dramaclip.engines.narration.models import (
    PlanData,
    StoryBeat,
    Storyline,
    StorySpine,
)
from dramaclip.engines.narration.plan_inputs import (
    audio_of,
    parse_beats,
    parse_conflicts,
    parse_highlights,
    silences_of,
    visual_frames_of,
)
from dramaclip.engines.semantic.llm_client import is_configured
from dramaclip.engines.semantic.models import ConflictScore, HighlightSegment
from dramaclip.flows import increment_gate
from dramaclip.flows.long_story_inputs import (
    episode_profile as _episode_profile,
)
from dramaclip.flows.long_story_inputs import (
    episode_suspense as _episode_suspense,
)
from dramaclip.flows.long_story_inputs import (
    storyline_for_span as _storyline_for_span,
)
from dramaclip.flows.long_story_inputs import (
    window_hook as _binge_window_hook,
)
from dramaclip.flows.narration_inputs import (
    SPEAKER_MAPPING_SETTINGS_KEY as SPEAKER_MAPPING_SETTINGS_KEY,  # noqa: F401 - API 兼容重导出
)
from dramaclip.flows.narration_inputs import (
    apply_speaker_mapping as _apply_speaker_mapping,
)
from dramaclip.flows.narration_inputs import (
    cast_hints_of_project as _cast_hints_of_project,
)
from dramaclip.flows.narration_inputs import (
    collect_episode_inputs as _collect_episode_inputs,
)
from dramaclip.flows.narration_inputs import (
    speaker_mapping_of as _speaker_mapping_of,
)
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo


def _score_batch(
    context: AppContext, job_id: str, project_id: str, settings: dict[str, str]
) -> None:
    """B10 尾部评分：整批一次 LLM 往返，写三列软信号。

    任何失败（未配置/网关坏/产出全废）都只留一句日志：评分是排序信号，
    绝不让规划 job 因它变红——job 的成败只由方案生成本身决定。
    落分后用 hook_power 复评钩子与综合分 L2；仅状态/缺陷变化时写库，失败不影响主流程。
    """
    if not is_configured(settings):
        return  # 没配 LLM 的项目：静默跳过，不发请求不留错误
    rows = plans_repo.list_by_batch(context.conn, project_id, job_id)
    if not rows:
        return
    # 纯原片剪辑设计上就没有旁白文案：拿「文案六维」去评它，
    # 评分器只能给全 1 分外加一句「补上开场首句口播」——那是把设计当缺陷报。
    # 真机实测：1.0 分把这两个模式永久踩在方案列表底部，建议还劝用户给不该有
    # 旁白的模式加旁白。它们不参与文案评分，score_total 留 NULL，
    # 由 rank_variants 的「无分沉底」处理，顺序语义不变。
    rows = [row for row in rows if row.get("narration_mode") not in _NO_TTS_MODES]
    if not rows:
        return
    try:
        scored = variant_scoring.score_variants(
            rows, settings, trace_dir=llm_trace_dir(context)
        )
    except Exception as exc:  # noqa: BLE001 - 评分失败不挡规划 job（业主红线）
        context.notifier.log("warn", f"方案评分跳过（不影响方案生成）: {exc}")
        # 评分调用失败（限流/超时/网络）不是内容不合格——
        # 把钩子未测行改记为 score_unavailable：导出守卫对它 fail-open（放行+标记），
        # 不再让一夜的云端抖动变成「0 条成品 + 整批待处理」。
        for failed_row in rows:
            try:
                plan = PlanData.model_validate(failed_row["plan_data"]).model_copy(
                    update={"defects": list(failed_row.get("defects") or [])}
                )
                updated = quality_gate.mark_score_unavailable(plan)
                new_status = grade(updated)
                if new_status != failed_row.get("status") or updated.defects != list(
                    failed_row.get("defects") or []
                ):
                    plans_repo.set_gate(
                        context.conn,
                        str(failed_row.get("id")),
                        status=new_status,
                        defects_json=(
                            json.dumps(updated.defects, ensure_ascii=False)
                            if updated.defects
                            else None
                        ),
                    )
            except Exception as mark_exc:  # noqa: BLE001 - 标记失败不拖垮评分尾部
                context.notifier.log(
                    "warn", f"评分不可用标记跳过 {failed_row.get('id')}: {str(mark_exc)[:100]}"
                )
        return
    by_id = {str(row.get("id")): row for row in rows}
    for plan_id, entry in scored.items():
        dims = dict(entry["dims"] or {})
        row = by_id.get(str(plan_id))
        if row is not None:
            # 把评分时的文案指纹记进 score_dims——改稿后指纹对不上就是
            # 「分数过期」，读接口据此标 score_stale，质量门不再拿过期分做硬拦截。
            with contextlib.suppress(Exception):  # 指纹只是过期判据，算不出就不记
                dims["_text_sig"] = quality_gate.text_signature(
                    PlanData.model_validate(row["plan_data"])
                )
        plans_repo.set_scores(
            context.conn,
            plan_id,
            float(entry["total"]),
            dims,
            str(entry.get("suggestion") or ""),
        )
        if row is None:
            continue
        try:
            plan = PlanData.model_validate(row["plan_data"]).model_copy(
                update={"defects": list(row.get("defects") or [])}
            )
            updated = quality_score_feedback.apply_score_feedback(plan, dims, entry.get("total"))
            new_status = grade(updated)
            old_defects = list(row.get("defects") or [])
            if new_status != row.get("status") or updated.defects != old_defects:
                defects_json = (
                    json.dumps(updated.defects, ensure_ascii=False)
                    if updated.defects
                    else None
                )
                plans_repo.set_gate(
                    context.conn,
                    str(plan_id),
                    status=new_status,
                    defects_json=defects_json,
                )
        except Exception as exc:  # noqa: BLE001 - 复评失败不拖垮评分尾部
            context.notifier.log(
                "warn", f"评分后质量门复评跳过 {plan_id}: {str(exc)[:100]}"
            )
    context.notifier.log("info", f"方案评分完成：{len(scored)}/{len(rows)} 条")


def _collect_prior_texts(context: AppContext, project_id: str, *, limit: int = 3) -> list[str]:
    """同剧既往稿的解说文本（最近 limit 条 ready）：跨稿人物介绍重复规则的比对源。

    追更观众看的是同剧的多条视频——上一条介绍过的人物这一条再走全套就是浪费。
    只取 ready（draft 是有缺陷被拦下的稿，它的重复不该污染比对基准）；文本直接
    拼槽位 text（不拼 brief），经 settings 进剧本链的 audit（不进生成 prompt，
    不占上下文预算）。
    """
    texts: list[str] = []
    for row in plans_repo.list_by_project(context.conn, project_id):
        if len(texts) >= limit:
            break
        if row.get("status") != "ready":
            continue
        raw = row.get("plan_data")
        try:
            plan_data = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            continue
        if not isinstance(plan_data, dict):
            continue
        slots = [
            str(item.get("text", "")).strip()
            for item in plan_data.get("narration_texts") or []
            if item.get("text")
        ]
        joined = "\n".join(slots)
        if joined.strip():
            texts.append(joined)
    return texts


_REWRITE_PUNCT = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")


def _norm_slot(text: str) -> str:
    return _REWRITE_PUNCT.sub("", str(text or ""))


def _rewrite_target_ids(plan: PlanData, report: Any) -> list[str]:
    """把复述缺口落成具体槽位：只重写这些槽，最多三槽。

    缺口句优先按原文定位；没有原句可定位时按槽位角色兜底（目标→身份槽，
    悬念→悬念槽/倒二槽）。一处也定位不到说明这条稿的病因在选题（取材/
    脊柱），重写只会换措辞——返回空表，调用方回选题、不付重写钱。
    """
    texts = plan.narration_texts
    ids: list[str] = []

    def add(slot_id: str) -> None:
        if slot_id and slot_id not in ids:
            ids.append(slot_id)

    def by_quote(quote: str) -> bool:
        quote_norm = _norm_slot(quote)
        if not quote_norm:
            return False
        for text in texts:
            if quote_norm in _norm_slot(text.text):
                add(text.id)
                return True
        return False

    def by_role(role: str, fallback_index: int) -> None:
        for text in texts:
            if text.role == role:
                add(text.id)
                return
        if texts:
            add(texts[fallback_index if fallback_index >= -len(texts) else 0].id)

    goal_missing = not report.answer("goal")
    suspense_missing = not report.answer("unresolved")
    if goal_missing:
        if report.goal_gap:
            by_quote(report.goal_gap)
        if not ids:
            by_role("身份与目标", 0)
    if suspense_missing:
        located = by_quote(report.suspense_gap) if report.suspense_gap else False
        if not located:
            by_role("悬念", -2)
    for confusion in report.confusions:
        by_quote(str(confusion.get("quote") or ""))
        if len(ids) >= 3:
            break
    if not ids and len(texts) == 1:
        add(texts[0].id)
    return ids[:3]


def _retell_notes(report: Any) -> list[str]:
    """复述卡点 → 定向改稿提示（规则族与剧本族重写共用）。"""
    # 卡点带原句定位（quote=哪句卡住）：只给 note（「太密」）不定位，重写模型只能全篇盲改
    notes = [
        f"复述卡点：{c.get('note', '')}（原句：{c.get('quote', '')[:40]}）"
        if c.get('quote') else f"复述卡点：{c.get('note', '')}"
        for c in report.confusions[:4]
    ]
    notes.extend(report.reasons)
    # 层次两项（2026-12-08）：原地打转与开场泄底不进 verdict，但要带原句喂给重写
    # 环节——只说「太平」模型只会再换一遍措辞，点出哪一句没推进才有靶子。
    notes.extend(
        f"原地打转：{item.get('note', '')}（原句：{str(item.get('quote', ''))[:40]}）"
        for item in getattr(report, "flat", [])[:2]
    )
    if getattr(report, "spoiler", ""):
        notes.append(
            "层次错位：开场就把后面的答案说了"
            f"（原句：{str(report.spoiler)[:40]}）——把「后来」留到收尾，开场只留缺口"
        )
    return notes


def _rewrite_copy_by_retell(
    context: AppContext,
    plan: PlanData,
    material: MaterialByEpisode,
    settings: dict[str, str],
    mode_label: str,
    angle_block: str,
    trace_dir: Path | None,
    angle_name: str = "",
) -> PlanData:
    """复述驱动的重写循环：初稿不达标 → 带卡点重写一次 → 择优保留（批 ① 下半）。

    择优判据：重写稿复述达标才换血，否则保原稿（重写是有成本的，不靠新鲜感换血）。
    重写走同一 copywriter 链，feedback 只喂复述卡点与缺失项——让模型知道哪里
    听不懂，而不是让它自由发挥。
    """
    first_report = _retell_gate(
        plan, settings, trace_dir, context.notifier, context=context, round_index=1
    )
    if first_report is None:
        return quality_gate.mark_retell_run(
            plan, report=None, enabled=settings.get("narration.retell_check", "1") == "1"
        )
    if first_report.passed:
        return quality_gate.mark_retell(plan, passed=True)
    if settings.get("narration.rewrite_loop", "1") != "1":
        return quality_gate.mark_retell(plan, passed=False, report=first_report)

    notes = _retell_notes(first_report)
    target_ids = _rewrite_target_ids(plan, first_report)
    if not target_ids:
        context.notifier.log(
            "warning", "复述缺口无法定位到任一槽位，回选题，不付重写钱"
        )
        return quality_gate.mark_retell(plan, passed=False, report=first_report)
    # 评分器六维诊断并流（2026-10-20 审计①）：两个 LLM 各看一半——复述抓
    # 「听不懂」，评分抓「不吸引」（节奏/钩子/CTA）；只喂复述卡点会把可读但
    # 平的稿放行。单稿调用只在本分支发生（初稿不达标才评），不是每条方案付费。
    try:
        score_note = variant_scoring.score_one(
            plan.model_dump(), angle_name, settings, trace_dir=trace_dir
        )
    except Exception:  # noqa: BLE001 - 诊断是增益不是依赖：任何失败只缺建议
        score_note = None
    if score_note is not None and str(score_note.get("suggestion") or "").strip():
        notes.append(f"评分建议：{str(score_note['suggestion']).strip()}")
    feedback = "；".join(notes)
    context.notifier.log("info", f"复述不达标，带卡点重写一轮（{feedback[:80]}）")
    try:
        rewritten = copywriter.write_plan_copy(
            plan,
            material,
            settings,
            mode_label=mode_label,
            angle_block=angle_block,
            trace_dir=trace_dir,
            rewrite_notes=feedback,
            target_ids=target_ids,
        )
    except Exception as exc:  # noqa: BLE001 - 重写失败保留原稿，不阻塞出片
        context.notifier.log("warning", f"重写失败保留原稿：{str(exc)[:120]}")
        return quality_gate.mark_retell(plan, passed=False, report=first_report)

    second_report = _retell_gate(
        rewritten, settings, trace_dir, context.notifier, context=context, round_index=2
    )
    if second_report is not None and second_report.passed:
        context.notifier.log("info", "重写稿复述达标，采用重写稿")
        return quality_gate.mark_retell(rewritten, passed=True)
    if (
        second_report is not None
        and first_report is not None
        and len(second_report.confusions) < len(first_report.confusions)
        and len(second_report.reasons) < len(first_report.reasons)
    ):
        # 严格更优也换血：卡点 6→2 的重写稿比原稿真实进步，全有全无会把
        # 真改进丢掉白付一轮 LLM（2026-11-04 审查 #4）。
        context.notifier.log(
            "info",
            f"重写稿未达标但严格更优（卡点 {len(first_report.confusions)}→"
            f"{len(second_report.confusions)}，理由 {len(first_report.reasons)}→"
            f"{len(second_report.reasons)}），采用重写稿",
        )
        return quality_gate.mark_retell(rewritten, passed=False, report=second_report)
    context.notifier.log("warning", "重写稿复述仍未达标，保留原稿")
    return quality_gate.mark_retell(plan, passed=False, report=first_report)


def _rewrite_copy_until_retellable(
    context: AppContext,
    plan: PlanData,
    material: MaterialByEpisode,
    settings: dict[str, str],
    mode_label: str,
    angle_block: str,
    trace_dir: Path | None,
    angle_name: str = "",
) -> PlanData:
    """复述重写收口后再跑有效增量自检（advisory 落报告；strict 失败可再重写一轮）。"""
    plan = _rewrite_copy_by_retell(
        context, plan, material, settings, mode_label, angle_block, trace_dir, angle_name
    )

    def rewrite(current: PlanData, hints: list[str]) -> PlanData:
        target_ids = increment_gate.retell_streak_target_ids(current, current.increment)
        return copywriter.write_plan_copy(
            current,
            material,
            settings,
            mode_label=mode_label,
            angle_block=angle_block,
            trace_dir=trace_dir,
            rewrite_notes="有效增量自检建议：" + "；".join(hints),
            **({"target_ids": target_ids} if target_ids else {}),
        )

    return increment_gate.apply_increment_gate(
        context.notifier,
        plan,
        settings,
        source_context=increment_gate.transcript_from_material(material),
        trace_dir=trace_dir,
        rewrite=rewrite,
    )


def _finalize_scripted_retell_only(
    context: AppContext,
    plan: PlanData,
    *,
    scoped: list[dict[str, Any]],
    settings: dict[str, str],
    angle_block: str,
    trace_dir: Path | None,
    past_copies: list[str] | None,
    meta: dict[str, Any],
) -> PlanData:
    """剧本驱动方案的复述质检与带卡点重写：与规则族同一 L1 口径。

    初稿不达标 → 把复述卡点附在角度块后重生成一版剧本 → 达标或严格更优才换稿；
    预算用尽仍不达标落 quality 失败行，方案进入 needs_review 待人工裁决。
    """
    first = _retell_gate(plan, settings, trace_dir, context.notifier, context=context)
    if first is None:
        return quality_gate.mark_retell_run(
            plan, report=None, enabled=settings.get("narration.retell_check", "1") == "1"
        )
    if first.passed:
        return quality_gate.mark_retell(plan, passed=True)
    if settings.get("narration.rewrite_loop", "1") != "1":
        return quality_gate.mark_retell(plan, passed=False, report=first)
    notes = _retell_notes(first)
    context.notifier.log(
        "info", f"复述不达标，带卡点重写一轮（{'；'.join(notes)[:80]}）"
    )
    rewrite_block = (
        angle_block
        + "\n\n上一版复述质检指出的问题，重写时逐条改掉：\n"
        + "\n".join(f"- {item}" for item in notes)
    )
    try:
        rewritten, _used = script_driver.script_dialogue_plan(
            scoped,
            settings,
            angle_block=rewrite_block,
            trace_dir=trace_dir,
            past_copies=past_copies,
        )
        rewritten = rewritten.model_copy(update=meta)
    except Exception as exc:  # noqa: BLE001 - 重写失败保留原稿
        context.notifier.log("warning", f"剧本重写失败保留原稿：{str(exc)[:120]}")
        return quality_gate.mark_retell(plan, passed=False, report=first)
    second = _retell_gate(
        rewritten, settings, trace_dir, context.notifier, context=context, round_index=2
    )
    if second is not None and second.passed:
        context.notifier.log("info", "重写稿复述达标，采用重写稿")
        return quality_gate.mark_retell(rewritten, passed=True)
    if (
        second is not None
        and len(second.confusions) < len(first.confusions)
        and len(second.reasons) < len(first.reasons)
    ):
        context.notifier.log("info", "重写稿未达标但严格更优，采用重写稿")
        return quality_gate.mark_retell(rewritten, passed=False, report=second)
    context.notifier.log("warning", "重写稿复述仍未达标，保留原稿")
    return quality_gate.mark_retell(plan, passed=False, report=first)


def _finalize_scripted_retell(
    context: AppContext,
    plan: PlanData,
    *,
    scoped: list[dict[str, Any]],
    settings: dict[str, str],
    angle_block: str,
    trace_dir: Path | None,
    past_copies: list[str] | None,
    meta: dict[str, Any],
) -> PlanData:
    """剧本链复述收口后接有效增量自检；strict 失败带建议重生成一版并择优。"""
    plan = _finalize_scripted_retell_only(
        context, plan, scoped=scoped, settings=settings,
        angle_block=angle_block, trace_dir=trace_dir, past_copies=past_copies, meta=meta,
    )

    def rewrite(current: PlanData, hints: list[str]) -> PlanData:
        block = (
            angle_block + "\n\n有效增量自检建议：\n"
            + "\n".join(f"- {h}" for h in hints)
        )
        rewritten, _used = script_driver.script_dialogue_plan(
            scoped, settings, angle_block=block, trace_dir=trace_dir,
            past_copies=past_copies,
        )
        return rewritten.model_copy(
            update={**meta, "retell_passed": current.retell_passed}
        )

    return increment_gate.apply_increment_gate(
        context.notifier,
        plan,
        settings,
        source_context=increment_gate.transcript_from_inputs(scoped),
        trace_dir=trace_dir,
        rewrite=rewrite,
    )


def _original_dialogue_annex(context: AppContext, plan: PlanData) -> str:
    """原声窗台词摘录：观众听到的另一半剧情，给复述裁判当上下文。

    每个原声段抽窗内 ASR 行（至多 6 行），标注时间窗——旁白仍是主体（卡点
    quote 定位以旁白为锚），原声做补充；集无分析记录/窗内无台词则该段跳过。
    """
    lines: list[str] = []
    for segment in plan.timeline:
        if segment.audio != "original":
            continue
        try:
            record = analysis_repo.get(context.conn, str(segment.episode_id))
        except Exception:  # noqa: BLE001 - 软质检的增益输入，坏行跳过
            continue
        if record is None:
            continue
        rows = [
            item
            for item in narration_pipeline.parse_asr_segments(
                str(record.get("asr_segments") or "")
            )
            if float(segment.start) - 1e-6 <= item.start < float(segment.end)
        ]
        texts = [row.text for row in rows if str(row.text).strip()][:6]
        if texts:
            lines.append(
                f"〔原声 {float(segment.start):.0f}s-{float(segment.end):.0f}s〕"
                + " ".join(str(t) for t in texts)
            )
    return "\n".join(lines)


def _retell_gate(
    plan: PlanData,
    settings: dict[str, str],
    trace_dir: Path | None,
    notifier: Any,
    *,
    context: AppContext | None = None,
    round_index: int = 1,
) -> Any | None:
    """复述测试（软质检）：无上下文观众闭卷复述，结论进 trace 供审计；失败不阻塞出片。

    裁判读的文本=旁白全文+原声窗台词摘录（context 可得时）：cross/对谈等
    模式剧情大量由原声对白承载，只听旁白必然误报 jump/人物记混，卡点定位
    失真（2026-11-04 审查 #2）。trace 按 job/angle/variant/round/trace_id 命名，
    重写循环的改前/改后对比证据不会互相覆盖（#3）。
    返回 RetellReport 供重写循环取卡点；关闭/跳过/失败返回 None——retell 走
    真实 LLM 客户端，桩覆盖不到就别让它等（如测试桩环境）。
    """
    from dramaclip.engines.narration.retell import retell_check
    from dramaclip.engines.semantic.llm_client import client_for

    if settings.get("narration.retell_check", "1") != "1":
        return None
    text = "\n".join(item.text for item in plan.narration_texts)
    annex = _original_dialogue_annex(context, plan) if context is not None else ""
    if annex:
        text = f"{text}\n\n{annex}" if text.strip() else annex
    if not text.strip():
        return None
    try:
        client = client_for(settings)
        report = retell_check(text, client)
    except Exception as exc:  # noqa: BLE001 - 软质检任何失败都降级跳过
        notifier.log("warning", f"复述测试跳过：{str(exc)[:120]}")
        return None
    if trace_dir is not None:
        llm_trace.dump_trace(
            trace_dir / llm_trace.trace_filename("retell", round_index=round_index),
            report.to_json(),
        )
    notifier.log(
        "info" if report.passed else "warning",
        f"复述测试：{report.summary_line()}"
        + (f"（首条卡点：{report.confusions[0]['note']}）" if report.confusions else ""),
    )
    return report

# ---------------------------------------------------------------------------
# 选题变体与重叠裁决（②-2 下沉）：api 主循环按它选题、判兄弟重叠。
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Variant:
    """一条待产出的方案：取材意图（名字/理由/集号/母题）+ 成稿时注入的角度块。
    """

    name: str
    reason: str
    episode_numbers: list[int]
    angle_block: str
    arc: str = ""
    spine: StorySpine | None = None
    # warn 证据档下放行但未逐句接地的说明：随方案落库并在卡片提示「证据待核」，
    # 不参与文案生成约束（问题句已在选题验收时从 spine.evidence 移除）。
    evidence_warnings: tuple[str, ...] = ()
    # 零文案故事线（2026-12-23）：拍点/爆点/结尾均已逐句接地；剪辑期按线选窗。
    # None = 旧角度 / 旧冻结 / 确定性兜底取不到台词，剪辑层退回老的时间序高光合集。
    storyline: Storyline | None = None


def line_signature(storyline: Storyline | None) -> str:
    """故事线签名（跨批避重）：对已接地的拍点/爆点/结尾引文归一后取短哈希。

    不依赖角度名（模型换个名字仍是同一条线）；旧库行缺 storyline 时返回空串，
    调用方退化为按角度名比对。
    """
    if storyline is None:
        return ""
    beats = [
        *storyline.beats,
        *([storyline.climax] if storyline.climax is not None else []),
        *([storyline.ending] if storyline.ending is not None else []),
    ]
    parts: list[str] = []
    for beat in beats:
        norm = angle_evidence.normalize(str(beat.quote or ""))
        if norm:
            parts.append(f"{int(beat.episode)}:{norm}")
    if not parts:
        return ""
    return hashlib.sha1("|".join(sorted(set(parts))).encode("utf-8")).hexdigest()[:12]


def _slot_label(variant: _Variant, index: int) -> str:
    """点名用的人读标签：解说类是角度名，规则类没有角度名，退回「第 N 条」。"""
    return variant.name or f"第{index}条"


@dataclass(frozen=True)
class _OverlapHit:
    """与一条已接受兄弟方案的重叠：名字用来点名，比值用来判阈值与落库。"""

    name: str
    ratio: float


def _worst_overlap(
    plan: PlanData, accepted: list[tuple[_Variant, PlanData]]
) -> _OverlapHit | None:
    """与同模式已接受兄弟里最像的那条比；没有兄弟时回 None（不是 0.0）。
    """
    worst: _OverlapHit | None = None
    for index, (variant, other) in enumerate(accepted, start=1):
        ratio = overlap.overlap(plan, other)
        if worst is None or ratio > worst.ratio:
            worst = _OverlapHit(name=_slot_label(variant, index), ratio=ratio)
    return worst


def _reject_same_episode_sibling(
    mode: str, variant: _Variant, accepted: list[tuple[_Variant, PlanData]]
) -> None:
    """成稿**之前**的重叠闸门（R7）：同模式、**同一组取材集**的两条角度，取材必然逐秒相同。

    零文案模式带故事线时不适用：同集集合下的时间轴由故事线拍点选窗（以及交付
    形态重排）决定，不再逐秒相同——是否重叠交给成稿后的 `_reject_overlap` 按
    真实时间轴量。没有故事线的旧角度仍按原口径在成稿前拦掉，省一次成稿往返。
    """
    if mode in _SCRIPT_DRIVEN_MODES:
        return
    if mode in _NO_TTS_MODES and variant.storyline is not None:
        return
    wanted = frozenset(variant.episode_numbers)
    for index, (sibling, _plan) in enumerate(accepted, start=1):
        if frozenset(sibling.episode_numbers) == wanted:
            raise ValueError(
                f"取材与「{_slot_label(sibling, index)}」重叠 100%，"
                f"超过 {overlap.OVERLAP_LIMIT:.0%}"
                "——同模式同取材集的两条角度逐秒相同，这条角度不出（规格 §4.3）"
            )


def _line_quote(segments: list[Any], start: float, end: float) -> str:
    """窗口内最长的一句台词（信息量最大、最像爆点）；窗内无台词返回空串。"""
    inside = [
        seg
        for seg in segments
        if seg.end > start and seg.start < end and str(seg.text or "").strip()
    ]
    if not inside:
        return ""
    best = max(inside, key=lambda seg: (len(str(seg.text).strip()), seg.start))
    return str(best.text).strip()


def _episode_lines(context: AppContext, episode_id: str) -> tuple[list[Any], list[Any]]:
    """一集的 (台词段, 冲突场景)；缺记录/坏记录返回空表（兜底线退化为无故事线）。"""
    record = analysis_repo.get(context.conn, episode_id)
    if record is None:
        return [], []
    try:
        return (
            list(narration_pipeline.parse_asr_segments(record["asr_segments"])),
            list(parse_conflicts(record["conflict_scores"])),
        )
    except Exception:  # noqa: BLE001 - 兜底线不因单集坏数据判死
        return [], []


def _deterministic_storyline(
    context: AppContext, episode_inputs: list[dict[str, Any]], anchor: int
) -> tuple[Storyline | None, list[int]]:
    """确定性故事线（2026-12-23）：选题模型不可用时的兜底——不再是「只锚一集」，
    而是「爆点句（锚定集）+ 相邻集埋线句 + 锚定集收尾悬念句」拼成一条线。

    全部引文逐字取自该集转写（与选题链同一份接地语义：可被剪辑期对拍点定位）。
    返回 (故事线, 涉及集号)；取不到台词时返回 (None, [anchor])，剪辑层退回老路径。
    """
    by_number = {int(ep["number"]): str(ep["episode_id"]) for ep in episode_inputs}
    anchor_id = by_number.get(anchor)
    if anchor_id is None:
        return None, [anchor]
    asr, conflicts = _episode_lines(context, anchor_id)
    if not asr:
        return None, [anchor]
    top_scene = max(conflicts, key=lambda scene: scene.score, default=None)
    climax_quote = (
        _line_quote(asr, top_scene.start, top_scene.end) if top_scene is not None else ""
    )
    if not climax_quote:
        climax_quote = _line_quote(asr, 0.0, float("inf"))
    if not climax_quote:
        return None, [anchor]
    # 结尾悬念：优先取锚定集最后一句与爆点不同的台词（收尾停在未决处）。
    ending_quote = ""
    for seg in reversed(asr):
        text = str(seg.text or "").strip()
        if text and angle_evidence.normalize(text) != angle_evidence.normalize(climax_quote):
            ending_quote = text
            break
    if not ending_quote:
        ending_quote = climax_quote

    # 埋线/收束线优先取相邻集（先上一集再看下一集）：单集兜底会把整条线锁死在同一集，
    # 高光混剪/二创回顾最缺的「跨集」就消失了；同一条线首拍必须取自别集台词。
    climax_norm = angle_evidence.normalize(climax_quote)
    setup_number = None
    setup_quote = ""
    candidates = [anchor - 1, anchor + 1, *sorted(n for n in by_number if n != anchor)]
    for number in candidates:
        if number not in by_number or number == anchor:
            continue
        other_asr, other_conflicts = _episode_lines(context, by_number[number])
        other_top = max(other_conflicts, key=lambda scene: scene.score, default=None)
        quote = _line_quote(other_asr, other_top.start, other_top.end) if other_top else ""
        if not quote:
            quote = _line_quote(other_asr, 0.0, float("inf"))
        if quote and angle_evidence.normalize(quote) != climax_norm:
            setup_number, setup_quote = number, quote
            break
    if setup_number is None:
        # 没有相邻集可埋线（或凑不出不同拍点）：从锚定集爆点之前找一句当埋线，
        # 单集内仍是一条线（有前因句 + 爆点句 + 收尾句）。
        before = [
            seg
            for seg in asr
            if (top_scene is None or seg.start < top_scene.start)
            and angle_evidence.normalize(str(seg.text or "")) != climax_norm
            and str(seg.text or "").strip()
        ]
        setup_quote = str(before[0].text).strip() if before else ""
        setup_number = anchor
    if not setup_quote or angle_evidence.normalize(setup_quote) == climax_norm:
        # 实在凑不出两个不同拍点：仍给爆点+结尾，至少剪辑期按线选窗成立。
        words: list[StoryBeat] = [StoryBeat(episode=anchor, quote=climax_quote)]
        used = [anchor]
    else:
        words = [
            StoryBeat(episode=int(setup_number or anchor), quote=setup_quote),
            StoryBeat(episode=anchor, quote=climax_quote),
        ]
        used = sorted({anchor, setup_number or anchor})
    words.sort(key=lambda item: item.episode)
    storyline = Storyline(
        beats=words,
        climax=StoryBeat(episode=anchor, quote=climax_quote),
        ending=StoryBeat(episode=anchor, quote=ending_quote),
    )
    return storyline, used


def _deterministic_variants(
    context: AppContext,
    mode: str,
    label: str,
    episode_inputs: list[dict[str, Any]],
    k: int,
    excluded_angles: list[str],
) -> list[_Variant]:
    """零文案模式的兜底取材：按集冲突峰锚定，并拼一条「埋线→爆点→悬念」的故事线。

    2026-10-20 曾作为主路线，业主否掉——吸引力在跨集因果链，单集锚定出不了。
    现仅当选线 LLM 不可用/不合格时兜底：名字仍标「锚定第 N 集」（可读可排除），
    但内部带上确定性故事线（爆点句 + 相邻集埋线句 + 收尾悬念句），剪辑期按线
    选窗——不同锚点/不同故事线出的不再是同一部片。K 封顶于集数；无冲突数据的
    集排最后（按集号）。
    """
    ranked: list[tuple[int, int]] = []
    for episode in episode_inputs:
        peak = 0
        record = analysis_repo.get(context.conn, str(episode["episode_id"]))
        if record is not None and record.get("conflict_scores"):
            try:
                scores = json.loads(str(record["conflict_scores"]))
                peak = max(
                    (int(s.get("score") or 0) for s in scores if isinstance(s, dict)),
                    default=0,
                )
            except (json.JSONDecodeError, TypeError):
                peak = 0
        ranked.append((peak, int(episode["number"])))
    ranked.sort(key=lambda t: (-t[0], t[1]))
    variants: list[_Variant] = []
    for _peak, number in ranked:
        if len(variants) >= max(1, k):
            break
        name = f"{label}·锚定第{number}集"
        if name in excluded_angles:
            continue
        storyline, used = _deterministic_storyline(context, episode_inputs, number)
        if storyline is not None:
            reason = (
                f"以第 {number} 集爆点为锚的确定性故事线："
                f"带第 {'、'.join(str(n) for n in used if n != number)} 集埋线、收在悬念句"
                if any(n != number for n in used)
                else f"以第 {number} 集爆点为锚的确定性故事线：爆点句 + 收尾悬念句"
            )
        else:
            reason = f"以第 {number} 集冲突峰为锚的确定性取材（零文案模式不跑选题模型）"
        variants.append(
            _Variant(
                name=name,
                reason=reason,
                episode_numbers=[number] if storyline is None else used,
                angle_block="",
                arc="",
                storyline=storyline,
            )
        )
    return variants


def _binge_variants(
    context: AppContext,
    label: str,
    episode_inputs: list[dict[str, Any]],
    k: int,
    excluded_angles: list[str],
    settings: dict[str, str] | None = None,
    candidate_storylines: list[dict[str, Any]] | None = None,
) -> list[_Variant]:
    """长剧情：K 条 = K 个互不重叠的连续集窗口。

    与其他模式的根本区别：它的编排是确定性的（同一窗口重跑逐帧相同），所以变体
    不能靠「换个叙事角度」（_angle_variants），也不能靠「换一个锚定集」
    （_deterministic_variants 的单集锚定会把长剧情退化回原声直出）。唯一成立的
    变体轴是**换一段集**。窗口宽度可配 2–5 集（默认 3），凑不满时降到 2 集；
    连 2 集都凑不出时明确报错（调用方提示改用原声/单集解说），不硬凑一集。
    2026-12-23 故事线化：窗口排序额外偏爱收官集停在悬念的窗口，窗口名带线名
    （冲突峰那场的理由）、理由说清这条线从哪铺到哪。
    """
    profile = _episode_profile(context, episode_inputs)
    suspense = _episode_suspense(context, episode_inputs)
    chosen = _binge_windows(profile, k, suspense, _binge_window_width(settings))
    if not chosen:
        usable = sum(1 for _peak, ok in profile.values() if ok)
        raise ValueError(
            f"长剧情至少需要连续 {_BINGE_WINDOW_MIN} 集可编排素材（当前可用 {usable} 集）"
            "——只有 1 集时请改用纯原片或单集解说"
        )

    variants: list[_Variant] = []
    for span in chosen:
        hook = _binge_window_hook(context, episode_inputs, span)
        base = f"{label}·第{span[0]}-{span[-1]}集"
        name = f"{base}·{hook}" if hook else base
        if name in excluded_angles or base in excluded_angles:
            continue
        if hook:
            reason = (
                f"第 {span[0]}–{span[-1]} 集连着放：「{hook}」这条线从第 {span[0]} 集铺到"
                f"第 {span[-1]} 集，收在悬念上——看到一半就想追全集"
            )
        else:
            reason = (
                f"第 {span[0]}–{span[-1]} 集连着放：这 {len(span)} 集冲突最密，"
                "看到一半就想追全集"
            )
        blocked = set(excluded_angles) | {name, base}
        storyline = _storyline_for_span(candidate_storylines, span, blocked)
        variants.append(
            _Variant(
                name=name,
                reason=reason,
                episode_numbers=list(span),
                angle_block="",
                storyline=storyline,
            )
        )
    return variants


def _angle_variants(
    context: AppContext,
    mode: str,
    label: str,
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
    k: int,
    excluded_angles: list[str],
    zero_copy: bool = False,
    promo_task: str = "",
    recent_angles: list[str] | None = None,
    candidate_storylines: list[dict[str, Any]] | None = None,
) -> list[_Variant]:
    """解说类：一次选题调用 → K 条卖点互异的角度（《定案二》）。

    ``zero_copy``：换零文案选线提示词（挑跨集故事线 + 命名 + 逐句接地的
    拍点/爆点/结尾），且不组装 angle_block——没有旁白槽位，结构卡无人可读。
    ``promo_task``：一剧三版的叙事任务，只进选题 prompt，不携带秒数。
    ``recent_angles``：最近几批已生成过的故事线（软避重，提示词里劝换线）。
    ``candidate_storylines``：分析完成后沉淀的项目故事线候选——已排除的过滤掉，
    其余进选题提示词优先沿用。
    """
    blocked = set(excluded_angles) | set(recent_angles or [])
    usable_candidates = [
        item
        for item in (candidate_storylines or [])
        if str(item.get("name") or "") not in blocked
    ]
    briefs = angles.select_angles(
        mode,
        mode_label=label,
        k=k,
        episode_inputs=episode_inputs,
        settings=settings,
        excluded=excluded_angles,
        trace_dir=llm_trace_dir(context),
        zero_copy=zero_copy,
        promo_task=promo_task,
        recent=list(recent_angles or []),
        candidates=usable_candidates if zero_copy else None,
    )
    # 人工显式选了风格：情绪配方让位（两套节拍永不同场，styles.is_manual_style）
    include_style = not styles_lib.is_manual_style(settings)
    return [
        _Variant(
            name=brief.name,
            reason=brief.reason,
            episode_numbers=brief.episode_numbers,
            angle_block=(
                "" if zero_copy
                else angles.prompt_block(brief, include_style=include_style, mode=mode)
            ),
            arc=brief.arc,
            spine=brief.spine,
            evidence_warnings=tuple(brief.warnings),
            storyline=brief.storyline() if zero_copy else None,
        )
        for brief in briefs
    ]


# ---------------------------------------------------------------------------
# 装配与设置（②-3 下沉）：api 主循环的任务级注入、集原料收集与真名映射。
# ---------------------------------------------------------------------------

def _casting_for(
    context: AppContext,
    episodes: list[dict[str, Any]],
    variant: _Variant,
    *,
    speaker_mapping: dict[str, str] | None = None,
) -> tuple[list[EpisodeScene], list[HighlightSegment], MaterialByEpisode]:
    """把意图点名的那几集装配成编排器要吃的三样东西（场景表 / 高光表 / 逐集台词）。
    """
    wanted = sorted(set(variant.episode_numbers))
    by_number = {int(episode["episode_number"]): episode for episode in episodes}
    missing = [number for number in wanted if number not in by_number]
    if missing:
        raise ValueError(f"取材集 {missing} 不在已完成分析的集里")

    scenes_by_episode: list[tuple[int, str, list[ConflictScore]]] = []
    highlights: list[HighlightSegment] = []
    material: MaterialByEpisode = {}
    for number in wanted:
        episode_id = str(by_number[number]["id"])
        record = analysis_repo.get(context.conn, episode_id)
        if record is None:
            raise ValueError(f"第 {number} 集分析记录缺失（本条方案点名要取它）")
        conflicts = parse_conflicts(record["conflict_scores"])
        if not conflicts:
            # 分析过但一个冲突场景都没出：这一集对时间轴贡献为零。留痕而不是静默剔除，
            # 否则卡片上的「取材集区间」会列一集实际上一帧都没出现的集（规格 §3.3）。
            context.notifier.log(
                "info", f"第 {number} 集没有冲突场景，本条方案取不到它的画面"
            )
        scenes_by_episode.append((number, episode_id, conflicts))
        highlights.extend(parse_highlights(record["highlights"]))
        audio = audio_of(record.get("audio_features"))
        raw_asr = narration_pipeline.parse_asr_segments(record["asr_segments"])
        ocr_spans = timed_spans_from_json(record.get("ocr_segments"))
        # ASR/OCR 句间停顿优先于满混音下失真的能量 speech_zones；两者皆空才回退能量法。
        silences = silences_of(audio, raw_asr, ocr_spans)
        material[episode_id] = casting.EpisodeMaterial(
            number=number,
            asr=_apply_speaker_mapping(raw_asr, speaker_mapping, episode_number=number),
            # 叫法取自**未映射**的原文：映射改的是说话人标签，不是台词里怎么喊人。
            cast=tuple(hotwords_engine.cast_terms([seg.text for seg in raw_asr])),
            beats=parse_beats(record["audio_features"]),
            # 语义层声画对位：画面轨帧进逐段填词（_slot_block 按取材区间切片消费）；
            # 未跑视觉轨的集空元组，槽位块落到「无画面轨」分档，行为不变。
            frames=tuple(visual_frames_of(record.get("visual_track"))),
            # 停顿图（T1 质批）：优先 ASR 句间间隙，句界吸附的精修依据
            silences=silences,
        )
    return casting.stamp(scenes_by_episode), highlights, material


def _inject_run_settings(
    context: AppContext,
    settings: dict[str, str],
    episodes: list[dict[str, Any]],
    modes: list[str],
) -> list[dict[str, Any]]:
    """任务级一次性注入：项目名、题材、跨集转写、口味层风格。返回跨集输入。
    """
    project_id = str(episodes[0]["project_id"])
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在: {project_id}")
    settings["_project_name"] = str(project["name"])
    record = analysis_repo.get(context.conn, str(episodes[0]["id"]))
    if record is not None and record["genre"]:
        settings["_genre"] = str(record["genre"])
    episode_inputs = _collect_episode_inputs(
        context, episodes, _speaker_mapping_of(settings)
    )
    # 剧里怎么喊人（OCR 字幕派生）：转写只有「角色A」时唯一可落地的合法称呼。
    settings["_cast_hints"] = _cast_hints_of_project(context, episodes)
    preferred = settings.get("narration.style_id")
    pinned = bool(preferred) and preferred != styles_lib.AUTO_STYLE_ID
    if any(mode in _NARRATION_MODES for mode in modes) and (episode_inputs or pinned):
        directives = str(
            script_driver.resolve_run_style(
                settings,
                episode_inputs,
                log=context.notifier.log,
                trace_dir=llm_trace_dir(context),
            ).get("directives", "")
        )
        # 风格种子（同剧不同人声口差异化）：与风格档正交的声口细节，每次规划
        # 随机抽一个（narration.style_seed 可钉死/可关）。并进指令串让两条链
        # （剧本/填词）同源吃到；单独落一份供母题配方场合存活与 trace 记账。
        seed_id, seed_text = style_seed.resolve(settings)
        settings["_style_seed_id"] = seed_id
        settings["_style_seed_text"] = seed_text
        settings["_style_directives"] = style_seed.merge(directives, seed_text)
    return episode_inputs


def _settle_failed(context: AppContext, job_id: str, error: str) -> None:
    """失败落库；行已终态时只记日志，绝不用记账错误顶掉原始异常。
    """
    try:
        context.job_store.mark_failed(job_id, error)
    except Exception as exc:  # 记账失败不该盖掉业务失败：原因一并写进日志
        context.notifier.log(
            "error", f"任务 {job_id} 状态写入失败({exc})；原始原因：{error}"
        )
