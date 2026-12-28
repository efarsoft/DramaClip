"""一键出样片的选片与准入编排。

自动路径与手动导出共用同一套可渲染口径：结构守卫与配音判定不另造分级，
直接复用导出接口；吸引力软提醒只随评估结果带出，供排序与界面标记，不阻止
自动提交。选中后的建导出记录、投递渲染也完全走导出提交函数，本模块不复制
副作用，避免出现「选择器说能出、提交时被拒」或重复建任务两套实现。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dramaclip.engines.narration.conversion import advisories
from dramaclip.engines.narration.models import PlanData
from dramaclip.flows import export_gate

# (context, plan_data, project_id) -> 不可用原因或 None
VoiceChecker = Callable[[Any, PlanData, str], str | None]
# (context, params) -> export.submit 的批量结果形状
Submitter = Callable[[Any, dict[str, Any]], dict[str, Any]]
# (context, plan_id) -> 在途导出记录或 None
ActiveFinder = Callable[[Any, str], dict[str, Any] | None]


def _field(row: Any, key: str, default: Any = None) -> Any:
    """同时兼容 dict 与 sqlite3.Row 的列读取（Row 没有 .get，缺列抛 IndexError）。"""
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def _plan_id(row: Any) -> str:
    return str(_field(row, "id") or _field(row, "plan_id") or "")


def _soft_notes(plan: PlanData) -> list[str]:
    """吸引力/节奏软提醒；算不出不影响准入（提醒是增强不是义务）。"""
    try:
        return [str(item) for item in advisories(plan)]
    except Exception:  # noqa: BLE001 - 软提醒失败不得拖垮选择
        return []


def _needs_voice(plan: PlanData) -> bool:
    # 与导出音色预检同一开关：没有解说文本（纯原片）就不需要配音。
    return bool(plan.narration_texts)


def _setting_flag(context: Any, key: str) -> bool:
    settings = getattr(context, "settings", None)
    if settings is None:
        return False
    try:
        return str(settings.get(key, "0")).strip().lower() in ("1", "true", "yes")
    except Exception:  # noqa: BLE001 - 读不到设置按默认关
        return False


def classify_plan(
    row: dict[str, Any], *,
    voice_issue: str | None = None,
    allow_untested_quality: bool = False,
) -> dict[str, Any]:
    """单条方案的准入结论。

    返回键：plan_id / exportable / reason_code / reason / advisories /
    needs_voice。结构守卫先于音色：结构已不可渲染时不再做配音探测。
    ``voice_issue`` 是项目级音色预检结论，由 :func:`pick_exportable` 统一解析
    后传入；直接调用本函数时也可自行注入。
    """
    plan_id = _plan_id(row)
    try:
        plan = PlanData.model_validate(_field(row, "plan_data"))
    except (TypeError, ValueError, KeyError):
        return {
            "plan_id": plan_id,
            "exportable": False,
            "reason_code": "plan_data_invalid",
            "reason": "方案数据损坏，无法校验可导出性",
            "advisories": [],
            "needs_voice": False,
        }

    notes = _soft_notes(plan)
    needs_voice = _needs_voice(plan)

    try:
        # 复用导出前唯一的可渲染守卫：状态、质量门、空时间轴、逐段缺文案、硬 blocker。
        export_gate.assert_renderable(
            row, plan, allow_untested_quality=allow_untested_quality
        )
    except export_gate.RenderGuardRejected as exc:
        return {
            "plan_id": plan_id,
            "exportable": False,
            "reason_code": exc.reason_code,
            "reason": exc.message,
            "advisories": notes,
            "needs_voice": needs_voice,
        }
    except (KeyError, TypeError) as exc:
        # 方案行缺少 status 等必备列：按未就绪处理，而不是让选择循环整体崩掉。
        return {
            "plan_id": plan_id,
            "exportable": False,
            "reason_code": export_gate.REASON_PLAN_NOT_READY,
            "reason": f"方案行不完整，无法校验可导出性: {exc}",
            "advisories": notes,
            "needs_voice": needs_voice,
        }

    if needs_voice and voice_issue:
        return {
            "plan_id": plan_id,
            "exportable": False,
            "reason_code": export_gate.REASON_VOICE_UNAVAILABLE,
            "reason": voice_issue,
            "advisories": notes,
            "needs_voice": True,
        }

    return {
        "plan_id": plan_id,
        "exportable": True,
        "reason_code": None,
        "reason": None,
        "advisories": notes,
        "needs_voice": needs_voice,
    }


def _default_voice_checker(
    context: Any, plan: PlanData, project_id: str
) -> str | None:
    return export_gate.voice_issue_or_none(context, plan, project_id)


def _default_active_finder(context: Any, plan_id: str) -> dict[str, Any] | None:
    conn = getattr(context, "conn", None)
    if conn is None:
        return None
    from dramaclip.infra.storage.repos import exports as exports_repo

    return exports_repo.find_active_by_plan(conn, plan_id)


def pick_exportable(
    context: Any,
    rows: list[dict[str, Any]],
    *,
    voice_checker: VoiceChecker | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """按给定顺序选第一条可自动导出的方案。

    返回 ``(选中行或 None, 逐条评估)``。排序（评分、故事线/冲突信号）由调用方
    在传入前完成，这里只做准入选择，不把吸引力软提醒当成拦截。

    音色是项目/引擎级结论：同一项目只探测一次并缓存；无解说的纯原片方案不被
    配音故障牵连，仍可被选中。
    """
    checker = voice_checker or _default_voice_checker
    allow_untested = _setting_flag(context, "export.allow_untested_quality")
    voice_cache: dict[str, str | None] = {}
    evaluations: list[dict[str, Any]] = []
    selected: dict[str, Any] | None = None

    for row in rows:
        verdict = classify_plan(row, allow_untested_quality=allow_untested)
        if verdict["exportable"] and verdict["needs_voice"]:
            project_id = str(_field(row, "project_id") or "")
            if project_id not in voice_cache:
                try:
                    plan = PlanData.model_validate(_field(row, "plan_data"))
                    voice_cache[project_id] = checker(context, plan, project_id)
                except Exception as exc:  # noqa: BLE001 - 探测异常按不可用给原因
                    voice_cache[project_id] = str(exc)
            issue = voice_cache[project_id]
            if issue:
                verdict["exportable"] = False
                verdict["reason_code"] = export_gate.REASON_VOICE_UNAVAILABLE
                verdict["reason"] = issue
        evaluations.append(verdict)
        if selected is None and verdict["exportable"]:
            selected = row

    return selected, evaluations


def _reject_item(plan_id: str, reason: str, code: str | None, notes: list[str]) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "reason": reason,
        "reason_code": code,
        "advisories": notes,
    }


def quick_export(
    context: Any,
    plan_ids: list[str] | None = None,
    *,
    rows: list[dict[str, Any]] | None = None,
    voice_checker: VoiceChecker | None = None,
    submitter: Submitter | None = None,
    find_active: ActiveFinder | None = None,
    expected_project_id: str | None = None,
) -> dict[str, Any]:
    """一键出样片：从候选里选第一条可导出方案并提交渲染。

    候选可直接给 ``rows``（调用方已通过方案列表拿到），或给 ``plan_ids`` 由
    方案仓储读取（重复 id 去重，不存在或不属于 ``expected_project_id`` 的逐条
    记 ``plan_not_found``，避免跨项目按 id 导出）。

    选中后的建导出记录与任务投递完全走导出提交函数；未选中时不产生任何导出
    副作用，返回每条候选的结构化拒绝原因。因单次自动出片只提交一条，其余本身
    可导出但未轮到的方案记入 ``skipped``，而不是失败。
    """
    candidates, rejected = _load_candidates(
        context,
        plan_ids,
        rows=rows,
        expected_project_id=expected_project_id,
    )

    selected, evaluations = pick_exportable(
        context, candidates, voice_checker=voice_checker
    )

    rejected.extend(
        _reject_item(
            item["plan_id"],
            item["reason"] or "方案不可导出",
            item["reason_code"],
            item["advisories"],
        )
        for item in evaluations
        if not item["exportable"]
    )
    skipped = [
        item["plan_id"]
        for item in evaluations
        if item["exportable"] and (selected is None or item["plan_id"] != _plan_id(selected))
    ]

    if selected is None:
        return {
            "selected": None,
            "exports": [],
            "skipped": skipped,
            "rejected": rejected,
            "advisories": [],
            "deduped": False,
        }

    return _submit_selected(
        context,
        selected,
        evaluations,
        skipped=skipped,
        rejected=rejected,
        finder=find_active,
        submitter=submitter,
    )


def _selected_notes(
    evaluations: list[dict[str, Any]], selected_id: str
) -> list[str]:
    return next(
        (item["advisories"] for item in evaluations if item["plan_id"] == selected_id),
        [],
    )


def _load_candidates(
    context: Any,
    plan_ids: list[str] | None,
    *,
    rows: list[dict[str, Any]] | None,
    expected_project_id: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把显式 rows 或 plan_ids（去重 + 项目归属校验）变成候选行与预拒绝清单。"""
    from dramaclip.infra.storage.repos import plans as plans_repo

    if rows is not None:
        return list(rows), []

    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_id in plan_ids or []:
        plan_id = str(raw_id)
        if plan_id in seen:
            continue
        seen.add(plan_id)
        row = plans_repo.get(context.conn, plan_id)
        if row is None or (
            expected_project_id
            and str(_field(row, "project_id")) != str(expected_project_id)
        ):
            rejected.append(
                _reject_item(
                    plan_id,
                    f"编排方案不存在或不属于当前项目: {plan_id}",
                    export_gate.REASON_PLAN_NOT_FOUND,
                    [],
                )
            )
            continue
        candidates.append(row)
    return candidates, rejected


def _find_active_export(
    finder: ActiveFinder | None, context: Any, selected_id: str
) -> dict[str, Any] | None:
    # 去重查询是兜底增强：读不到（锁/连接异常）按无在途继续，不挡住正常提交。
    resolve = finder or _default_active_finder
    try:
        return resolve(context, selected_id)
    except Exception:  # noqa: BLE001
        return None


def _submit_selected(
    context: Any,
    selected: dict[str, Any],
    evaluations: list[dict[str, Any]],
    *,
    skipped: list[str],
    rejected: list[dict[str, Any]],
    finder: ActiveFinder | None,
    submitter: Submitter | None,
) -> dict[str, Any]:
    """在途幂等复用或走统一导出提交，并汇总最终返回形状。"""
    selected_id = _plan_id(selected)
    notes = _selected_notes(evaluations, selected_id)

    # 自动路径幂等：同一方案已有排队/渲染中的导出就直接复用，不重复烧 TTS/渲染。
    # 仅作用于一键自动提交；手动导出的失败重试不走这里，仍允许重新提交。
    existing = _find_active_export(finder, context, selected_id)
    if existing is not None:
        return {
            "selected": selected_id,
            "exports": [
                {
                    "plan_id": selected_id,
                    "export_id": str(_field(existing, "id") or ""),
                    "job_id": None,
                    "deduped": True,
                }
            ],
            "skipped": skipped,
            "advisories": notes,
            "rejected": rejected,
            "deduped": True,
        }

    do_submit = submitter or export_gate.default_submitter()
    result = do_submit(context, {"plan_ids": [selected_id]})
    exports = list(result.get("exports") or [])
    submit_rejected = list(result.get("rejected") or [])
    merged_rejected = rejected + submit_rejected

    if not exports:
        # 选择与提交之间状态变化（并发删除、素材丢失等）：不伪造成功，
        # 透传导出守卫的拒绝原因，交由界面引导回审查页。
        return {
            "selected": None,
            "exports": [],
            "skipped": skipped,
            "rejected": merged_rejected,
            "advisories": notes,
            "deduped": False,
        }

    return {
        "selected": selected_id,
        "exports": exports,
        "skipped": skipped,
        "advisories": notes,
        "rejected": merged_rejected,
        "deduped": False,
    }
