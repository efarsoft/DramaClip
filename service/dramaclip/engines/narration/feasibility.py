"""规划期可播性预检（纯计算，零 TTS 费用）与时长短预算提示。

2026-12-23 全流程体检 P1：规划阶段不配音是对的（避免批量方案白花 TTS 费用），
副作用是审查页只有文案与取材，看不到「旁白估算时长 vs 可用画面窗口」——
问题只能等配音后到导出期才暴露。本模块用与门禁同源的 `pace.estimate_duration`
对每条旁白槽位做估算，结合候选窗与集时长给出 ok / tight / infeasible，随方案
读接口返回供审查卡展示；**只提示、不阻断出片**（出片期仍有收短/重排闭环兜底）。

同一份口径也用于编排期的 `pace_note`：强结构槽位（片头引子/CTA、长剧情导语）
和双人/独白等游标语义时间轴，会在写稿前拿到「可用画面最多约 X 秒（约 Y 字）」
的软目标；选景池/交叉长解说模式仍维持 2026-12-08 裁决「不把空隙秒数写进契约、
按实测音频挑画面」。超短悬念版三拍几何已于规则收口时删除，旧方案行按通用候选池
口径预检。
"""

from __future__ import annotations

from typing import Any

from dramaclip.engines.narration import pace
from dramaclip.engines.narration.models import PlanData

TIGHT_RATIO = 0.85
"""估算时长超过可用窗口的 85% 标「偏紧」：给实测语速波动留余量。"""

WINDOW_PACE_MODES = frozenset({"dual_host_chat", "inner_monologue"})
"""时间轴承载语义、TTS 后只做游标修补的模式；其最终规划窗可直接作为写稿软目标。"""


def budget_note(
    room_s: float, chars_per_second: float = pace.CHARS_PER_SECOND
) -> str:
    """强结构槽位的时长软参考文本；room<=0 返回空串（无可用画面不提示）。"""
    if room_s <= 0:
        return ""
    chars = pace.char_budget(room_s, chars_per_second)
    return f"可用画面最多约 {room_s:.1f} 秒（约 {chars} 字）"


def apply_planned_window_notes(
    plan: PlanData, settings: dict | None = None
) -> PlanData:
    """把游标模式的最终规划窗同步成写稿前时长软参考。

    选景池/交叉解说会在 TTS 后按实测时长重新挑更大的候选窗，不能用编排期占位窗
    限死文案；双人/独白的时间轴承载原声对位与集尾语义，TTS 后主要靠游标让位，
    因此集尾避让和句界吸附后的窗口是写稿前最可靠的容量提示。只改 ``pace_note``，
    不截断文案，也不删除槽位。
    """
    if plan.mode not in WINDOW_PACE_MODES:
        return plan

    chars_per_second = pace.planning_chars_per_second(settings)
    rooms: dict[str, float] = {}
    for segment in plan.timeline:
        slot_id = segment.narration_id
        if not slot_id or segment.audio not in ("narration", "ducked"):
            continue
        room = float(segment.end) - float(segment.start)
        if room > 0:
            rooms[str(slot_id)] = max(rooms.get(str(slot_id), 0.0), room)

    changed = False
    texts = list(plan.narration_texts)
    for index, item in enumerate(texts):
        room = rooms.get(item.id)
        if room is None:
            continue
        note = budget_note(room, chars_per_second)
        if note == item.pace_note:
            continue
        texts[index] = item.model_copy(update={"pace_note": note})
        changed = True

    return plan.model_copy(update={"narration_texts": texts}) if changed else plan


def _verdict(estimated_s: float, available_s: float) -> str:
    if estimated_s <= available_s * TIGHT_RATIO:
        return "ok"
    if estimated_s <= available_s + pace.SOURCE_FIT_TOL_S:
        return "tight"
    return "infeasible"


def _slot_row(
    slot_id: str,
    estimated_s: float,
    available_s: float,
    verdict: str,
    reason: str = "",
) -> dict[str, Any]:
    return {
        "slot": slot_id,
        "estimated_s": round(estimated_s, 1),
        "available_s": round(max(available_s, 0.0), 1),
        "gap_s": round(max(estimated_s - available_s, 0.0), 1),
        "verdict": verdict,
        "reason": reason,
    }


def _pool_slots(
    plan: PlanData, source_durations: dict[str, float]
) -> list[dict[str, Any]]:
    """通用候选池预检：按槽位在候选池里的最大可用窗对估算时长。"""
    pool = plan.scene_pool
    if not pool:
        return []
    scoped_ids = {candidate.slot_id for candidate in pool if candidate.slot_id}
    rows: list[dict[str, Any]] = []
    for text in plan.narration_texts:
        if not text.text.strip():
            continue
        subset = [candidate for candidate in pool if candidate.slot_id == text.id]
        if not subset and not scoped_ids:
            subset = list(pool)
        if not subset:
            continue
        available = max(max(candidate.end - candidate.start, 0.0) for candidate in subset)
        estimated = pace.estimate_duration(text.text)
        verdict = _verdict(estimated, available)
        reason = (
            ""
            if verdict == "ok"
            else f"该槽旁白估计 {estimated:.1f} 秒，候选画面最多 {available:.1f} 秒"
        )
        rows.append(_slot_row(text.id, estimated, available, verdict, reason))
    return rows


def precheck_plan(
    plan: PlanData, source_durations: dict[str, float] | None
) -> dict[str, Any]:
    """给一条规划期方案做可播性预检；结果只读、不写库、不触发 TTS。

    status: ok（全部宽裕）/ tight（偏紧或需收短）/ infeasible（最硬的几何放不下）/
    unknown（该模式无可计算的候选池，界面不展示）。
    """
    if not plan.narration_texts:
        return {"status": "ok", "slots": [], "note": ""}
    durations = source_durations or {}
    try:
        rows = _pool_slots(plan, durations)
    except Exception:  # noqa: BLE001 - 预检失败不能拖垮方案列表/详情
        return {"status": "unknown", "slots": [], "note": "可播性预检跳过"}
    if not rows:
        return {"status": "unknown", "slots": [], "note": ""}
    verdicts = [row["verdict"] for row in rows]
    if "infeasible" in verdicts:
        status = "infeasible"
    elif "tight" in verdicts:
        status = "tight"
    else:
        status = "ok"
    return {"status": status, "slots": rows, "note": ""}
