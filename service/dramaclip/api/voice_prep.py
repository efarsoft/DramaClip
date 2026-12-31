"""导出前配音准备：确保方案在渲染前有可用配音与标题。

自 export_render.py 拆出（拆分专项）：`_ensure_voiced` 在渲染前合成旁白
（含自动音色提取）、`_ensure_clone_voice` 为克隆引擎从剧集自动提取参考
音色、`_ensure_titles` 生成候选标题——三者都是「渲染前的增强项，失败
留痕不挡导出」。调用方是 api/export.py 的 `_run_export`。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.export_audit import _note_degraded, _note_export_warning
from dramaclip.engines.narration.eta import format_eta
from dramaclip.engines.narration.models import PlanData
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import voice_profiles as voice_profiles_repo

_VOICE_NEEDED_ENGINES = frozenset({"audiocpp"})


def _bound_profile(context: AppContext, project_id: str) -> dict[str, Any] | None:
    """项目绑定的音色卡（没绑= None，走旧三级回退）。

    卡被归档也要在这里读出来交下去：解析链会报「已归档」而不是静默换声——
    悄悄换成另一把嗓子，用户听完成片才发现，比当场失败糟得多。
    """
    profile_id = voice_profiles_repo.project_voice_id(context.conn, project_id)
    if not profile_id:
        return None
    return voice_profiles_repo.get(context.conn, profile_id)


def _voice_label(done: int, total: int, eta_s: float | None) -> str:
    """配音进度文案：段数 + 估算够了才带剩余时长（样本不足时只报段数）。"""
    suffix = format_eta(eta_s)
    return f"配音合成 {done}/{total} 段" + (f" · {suffix}" if suffix else "")


def _needs_voice(plan: PlanData) -> bool:
    by_id = {text.id: text for text in plan.narration_texts}
    for segment in plan.timeline:
        if segment.audio not in ("narration", "ducked"):
            continue
        slot = by_id.get(segment.narration_id or "")
        path = None if slot is None else slot.audio_path
        if not path or not Path(str(path)).is_file():
            return True
    return False


def _ensure_voiced(
    context: AppContext,
    plan_row: dict[str, Any],
    plan_data: PlanData,
    report: Callable[[float, str], None] | None = None,
    voice_reports: list[dict[str, Any]] | None = None,
    cancel: threading.Event | None = None,
) -> PlanData:
    """勾选导出时才配音：规划阶段故意不合成。克隆引擎没有参考音色时，
    先**自动从剧集提取**（主角最清晰的 4~10s 台词段，人声分离去 BGM）——
    自动化纪律：音色从哪来不该问用户，剧集本身就是最好的音色库。

    `report`：TTS 段进度出口（占导出进度 0~35% 波段）——TTS 是导出耗时大头，
    恒 0% 会被当成卡死（业主实测反馈）。
    `voice_reports`：渲染前那次音色提取的算力回执落点（导出账的首位）。"""
    project_id = str(plan_row["project_id"])
    from dramaclip.flows.plan_runner import _effective_settings

    settings = _effective_settings(context, project_id)
    bound_profile = _bound_profile(context, project_id)
    needs_voice = _needs_voice(plan_data)

    if needs_voice:
        _ensure_clone_voice(
            context,
            plan_row,
            project_id,
            episodes_repo,
            settings,
            voice_reports,
            mode=plan_data.mode,
        )

    if plan_data.mode == "dual_host_chat":
        from dramaclip.flows import export_gate

        dual_warning = export_gate.dual_voice_warning_or_none(
            context,
            plan_data,
            project_id,
            settings=settings,
            profile=bound_profile,
        )
        if dual_warning:
            _note_export_warning(context, "双人角色音色", dual_warning)

    if not needs_voice:
        return plan_data

    from dramaclip.api import narration as narration_api

    durations = {
        str(episode["id"]): float(episode["duration"] or 0.0)
        for episode in episodes_repo.list_by_project(context.conn, project_id)
    }

    def _voice_report(done: int, total: int, eta_s: float | None) -> None:
        """配音段进度：0~35% 波段；估算够了才带上剩余时长，不给假精度。"""
        if report is not None:
            report(round(35 * done / total, 1), _voice_label(done, total, eta_s))

    eta_state: list[float | None] = [None]

    def tts_progress(done: int, total: int) -> None:
        _voice_report(done, total, eta_state[0])

    def tts_eta(eta_s: float | None) -> None:
        eta_state[0] = eta_s

    voiced = narration_api._voice(
        context, plan_data, settings, durations,
        on_progress=tts_progress, on_eta=tts_eta, cancel=cancel,
        profile=bound_profile,
    )
    plans_repo.update_plan_data(context.conn, str(plan_row["id"]), voiced.model_dump())
    if _needs_voice(voiced):
        raise ValueError("旁白音频合成失败，不能用原声顶替")
    return voiced


def _clone_episode_rows(
    context: AppContext, project_id: str, episodes_repo: Any
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any] | None]]:
    rows = [
        {"id": row["id"], "source_path": row["source_path"]}
        for row in episodes_repo.list_by_project(context.conn, project_id)
        if row["status"] == "done"
    ]
    analysis_by_id = {
        str(row["id"]): analysis_repo.get(context.conn, str(row["id"])) for row in rows
    }
    return rows, analysis_by_id


def _store_setting(
    context: AppContext, settings: dict[str, str], key: str, value: str
) -> None:
    from dramaclip.infra.storage.repos import settings as settings_repo

    settings[key] = value
    settings_repo.set_value(context.conn, key, value)


def _extract_reference(
    context: AppContext,
    analysis_by_id: dict[str, dict[str, Any] | None],
    episode_rows: list[dict[str, Any]],
    voice_reports: list[dict[str, Any]] | None,
    *,
    speaker: str | None = None,
) -> dict[str, Any]:
    from dramaclip.engines.tts import auto_voice

    kwargs: dict[str, Any] = {"speaker": speaker} if speaker else {}
    result = auto_voice.extract_auto_voice(
        analysis_by_id, context.data_dir, episode_rows, **kwargs
    )
    if voice_reports is not None and result.get("compute") is not None:
        voice_reports.append(dict(result["compute"]))
    return result


def _log_auto_voice(
    context: AppContext,
    engine: str,
    speaker: str,
    result: dict[str, Any],
    slot: str = "",
) -> None:
    clean_note = (
        f"滤镜清洗（人声分离不可用：{result.get('clean_reason') or '未知原因'}）"
        if result.get("cleaned_with") == "filter"
        else "人声分离完成"
    )
    slot_note = f" {slot.upper()} 槽" if slot else ""
    context.notifier.log(
        "info",
        f"已自动从剧集提取参考音色（{speaker}，{result['seconds']}s，{clean_note}）"
        f"并设为 {engine}{slot_note} 参考",
    )


def _extract_main_reference(
    context: AppContext,
    settings: dict[str, str],
    voice_key: str,
    engine: str,
    episode_rows: list[dict[str, Any]],
    analysis_by_id: dict[str, dict[str, Any] | None],
    voice_reports: list[dict[str, Any]] | None,
) -> None:
    from dramaclip.engines.tts import auto_voice

    picked = auto_voice.pick_best_span(analysis_by_id, episode_rows)
    if picked is None:
        raise ValueError(
            "无法自动提取参考音色：本剧剧集分析里没有主角 4 秒以上的连续台词段。"
            "请先完成剧集分析，或在引擎中心把配音引擎切到 Edge（云端免费）"
        )
    row, _start, _end, speaker = picked
    result = _extract_reference(
        context,
        {str(row["id"]): analysis_by_id.get(str(row["id"]))},
        [{"id": row["id"], "source_path": row["source_path"]}],
        voice_reports,
    )
    _store_setting(context, settings, voice_key, result["path"])
    _log_auto_voice(context, engine, speaker, result)


def _dual_slot_state(
    settings: dict[str, str], fresh_all: dict[str, str], voice_key: str
) -> dict[str, str]:
    return {
        key: str(fresh_all.get(key) or settings.get(key) or "").strip()
        for key in (voice_key, f"{voice_key}.a", f"{voice_key}.b")
    }


def _fill_dual_slots(
    context: AppContext,
    settings: dict[str, str],
    voice_key: str,
    engine: str,
    episode_rows: list[dict[str, Any]],
    analysis_by_id: dict[str, dict[str, Any] | None],
    voice_reports: list[dict[str, Any]] | None,
) -> None:
    """补齐缺失的 A/B 槽；不足两位说话人时保持原配置，由双人预检告警。"""
    from dramaclip.engines.tts import auto_voice

    picked = auto_voice.pick_dual_spans(analysis_by_id, episode_rows)
    if len(picked) < 2:
        return
    for slot, span in zip(("a", "b"), picked, strict=True):
        key = f"{voice_key}.{slot}"
        if str(settings.get(key) or "").strip():
            continue
        speaker = span[3]
        try:
            result = _extract_reference(
                context,
                analysis_by_id,
                episode_rows,
                voice_reports,
                speaker=speaker,
            )
        except Exception as exc:  # noqa: BLE001 - 单槽失败保留已有配置，交给双人预检告警
            context.notifier.log(
                "warn",
                f"自动提取 {engine} {slot.upper()} 槽参考音色失败：{exc}",
            )
            continue
        _store_setting(context, settings, key, result["path"])
        _log_auto_voice(context, engine, speaker, result, slot=slot)


def _ensure_dual_voice_locked(
    context: AppContext,
    project_id: str,
    episodes_repo: Any,
    settings: dict[str, str],
    fresh_all: dict[str, str],
    engine: str,
    voice_key: str,
    voice_reports: list[dict[str, Any]] | None,
    *,
    fill_main: bool = True,
) -> None:
    from dramaclip.infra.storage.repos import settings as settings_repo

    state = _dual_slot_state(settings, fresh_all, voice_key)
    settings.update({key: value for key, value in state.items() if value})
    slot_a = f"{voice_key}.a"
    slot_b = f"{voice_key}.b"
    need_slots = not state[slot_a] or not state[slot_b]
    need_main = fill_main and not state[voice_key]
    if not need_slots and not need_main:
        return
    episode_rows, analysis_by_id = _clone_episode_rows(context, project_id, episodes_repo)
    if need_slots:
        _fill_dual_slots(
            context,
            settings,
            voice_key,
            engine,
            episode_rows,
            analysis_by_id,
            voice_reports,
        )
        state = _dual_slot_state(settings, settings_repo.get_all(context.conn), voice_key)
    if fill_main and not state[voice_key]:
        if state[slot_a]:
            _store_setting(context, settings, voice_key, state[slot_a])
        else:
            _extract_main_reference(
                context,
                settings,
                voice_key,
                engine,
                episode_rows,
                analysis_by_id,
                voice_reports,
            )


def _ensure_clone_voice(
    context: AppContext,
    plan_row: dict[str, Any],
    project_id: str,
    episodes_repo: Any,
    settings: dict[str, str],
    voice_reports: list[dict[str, Any]] | None = None,
    *,
    mode: str | None = None,
) -> None:
    """克隆引擎 + 未配参考音色 → 自动从本剧剧集提取主角音色并设为参考。

    用带说话人标签的分析数据：选台词字数最多的主角最清晰的 4~10s 连续段。
    写 DB + 就地改 settings 快照（后续 voice_for 读同一 dict）。提取失败
    （无分析/源缺失）原样抛——导出按失败处理，理由如实。

    一批出片会多条任务并发走到这里：提取全程持锁，且锁内重读 DB——
    手动提取按钮或兄弟任务刚写好的音色直接复用，不重复跑 MDX 分离。
    这次用哪块算力洗的参考，回执 append 进 `voice_reports`（导出账的首位）。

    双人模式额外为 `tts.voice.<引擎>.a/.b` 各提取一位说话人的参考音；
    主键缺失时复用 A 槽路径。说话人不足两人或单槽提取失败时不写假槽位，
    保留原配置并交给双人同源预检告警。

    项目绑定了音色卡时，主音色由卡决定：单人不自动提取；双人只补缺失的
    A/B 槽且绝不改写主键，避免全局键覆盖项目卡、造成旁白与对谈口径分叉。
    """
    from dramaclip.engines.tts import auto_voice
    from dramaclip.infra.storage.repos import settings as settings_repo

    engine = str(settings.get("tts.engine") or "edge").strip()
    if engine not in _VOICE_NEEDED_ENGINES:
        return
    voice_key = f"tts.voice.{engine}"
    slot_keys = (f"{voice_key}.a", f"{voice_key}.b")
    dual = mode == "dual_host_chat"
    bound = _bound_profile(context, project_id) is not None
    if dual:
        required = slot_keys if bound else (voice_key, *slot_keys)
        if all(str(settings.get(key) or "").strip() for key in required):
            return
    elif bound or str(settings.get(voice_key) or "").strip():
        return
    with auto_voice.extract_lock():
        fresh_all = settings_repo.get_all(context.conn)
        if dual:
            _ensure_dual_voice_locked(
                context,
                project_id,
                episodes_repo,
                settings,
                fresh_all,
                engine,
                voice_key,
                voice_reports,
                fill_main=not bound,
            )
            return
        fresh = str(fresh_all.get(voice_key) or "").strip()
        if fresh:
            settings[voice_key] = fresh
            return
        episode_rows, analysis_by_id = _clone_episode_rows(context, project_id, episodes_repo)
        _extract_main_reference(
            context,
            settings,
            voice_key,
            engine,
            episode_rows,
            analysis_by_id,
            voice_reports,
        )


def _ensure_titles(context: AppContext, plan_row: dict[str, Any]) -> None:
    """成片落库时带 8 条标题；已有标题或 LLM 不可用都不挡导出——但断供必须留痕。"""
    if plan_row.get("titles"):
        return
    from dramaclip.api import narration as narration_api

    try:
        narration_api.generate_titles(context, {"plan_id": str(plan_row["id"])})
    except Exception as exc:  # noqa: BLE001 - 标题是增强项，不许把已渲染的片子拖成失败
        _note_degraded(context, "候选标题生成", "封面没有字层标题、列表也无候选可选", exc)
