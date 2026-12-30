"""质量门：L1 质量维度的确定性判据与问题单行。

只做负向模式匹配，不做正向强制：能确定「开场是问候/自介」「结尾在总结升华」
「原声被掐半句」就报 L1；其余没命中一律放行，避免误杀。LLM 评分维度
（score_dims）只在存在时参与 hook_power 判定，缺失记 untested——未测不等于通过。

行形状沿用 PlanDefect（target="quality"），新增 reason_code / dimension /
quality_level / evidence 字段；L2 建议行也落同一张表（quality_level="L2"），
只进 issues 展示，不挡出片。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any

from dramaclip.engines.narration import audit as narration_audit
from dramaclip.engines.narration import mode_vocab, quality_limits
from dramaclip.engines.narration.conversion import CTA_TOKENS, _cta_text
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.quality_rhythm import rhythm_rows

TARGET = "quality"
_LAYER = "quality"

#: L1 原因码（= rule_id；落库与界面分类共用一份）。
REASON_HOOK_FAILED = "quality_hook_failed"
REASON_HOOK_UNTESTED = "quality_hook_untested"
REASON_RETELL_FAILED = "quality_retell_failed"
REASON_RETELL_UNTESTED = "quality_retell_untested"
REASON_INCREMENT_FAILED = "quality_increment_failed"
REASON_ORIGINAL_INCOMPLETE = "quality_original_incomplete"
REASON_ENDING_FAILED = "quality_ending_failed"
REASON_RHYTHM_STAGNANT = "quality_rhythm_stagnant"
REASON_LONG_INTRO_MISSING = "quality_long_intro_missing"
REASON_MODE_STRUCTURE = "quality_mode_structure"
REASON_FABRICATION = "quality_fabrication"
REASON_SCORE_LOW = "quality_score_low"
#: 评分调用失败（网络/限流/超时/额度）——不是内容不合格，是「没测成」。
#: 与 never-scored（没配 LLM / 没跑过评分）分开：前者导出守卫默认放行（fail-open），
#: 后者仍是 untested 默认不放行。
REASON_SCORE_UNAVAILABLE = "quality_score_unavailable"

#: 未测标记码：state=fail 优先于 untested 优先于 pass（见 state_of）。
UNTESTED_REASONS = frozenset(
    {REASON_HOOK_UNTESTED, REASON_RETELL_UNTESTED, REASON_SCORE_UNAVAILABLE}
)

#: 「没测成」类：只说明评分/复述基础设施故障，导出守卫对它们 fail-open（不拦，只标）。
SCORE_UNAVAILABLE_REASONS = frozenset({REASON_SCORE_UNAVAILABLE})

#: 重写循环自己管理的行：apply / apply_hook 永不覆盖。
_RETELL_RULES = frozenset({REASON_RETELL_FAILED, REASON_RETELL_UNTESTED})

_DIMENSION: dict[str, str] = {
    REASON_HOOK_FAILED: "Q1",
    REASON_HOOK_UNTESTED: "Q1",
    REASON_RETELL_FAILED: "Q2",
    REASON_RETELL_UNTESTED: "Q2",
    REASON_FABRICATION: "Q2",
    REASON_LONG_INTRO_MISSING: "Q2",
    REASON_INCREMENT_FAILED: "Q3",
    REASON_ORIGINAL_INCOMPLETE: "Q4",
    REASON_MODE_STRUCTURE: "Q4",
    REASON_ENDING_FAILED: "Q5",
    REASON_RHYTHM_STAGNANT: "Q5",
    REASON_SCORE_LOW: "overall",
    REASON_SCORE_UNAVAILABLE: "Q1",
}

#: mode_audit 规则 → 质量门升级（L1）与镜像（L2）。
_MODE_L1 = frozenset(
    rule for policy in mode_vocab.MODE_POLICIES for rule in policy.l1_rules
) | frozenset({"MODE_LONG_NO_ORIGINAL", "MODE_LONG_NO_CLOSING_HOOK"})
_MODE_L2: dict[str, str] = {
    "MODE_ORDER_INVERTED": "Q5",
    "MODE_RAW_DIALOGUE_GAP": "Q4",
}

#: 开场负向匹配：问候/自介/铺垫。锚定在前缀的几条避免误伤剧情台词里的「你好」「我是」。
_OPENING_PREFIX = re.compile(r"^\s*(?:你好|大家好|哈喽|嗨|我是)")
_OPENING_ANY = (
    "今天给大家",
    "欢迎来到",
    "欢迎收看",
    "今天我们来",
    "今天跟大家",
    "咱们今天",
    "本期",
)

#: 结尾负向匹配：总结/升华/口号。含 CTA 落点的结尾先放行。
_ENDING_PATTERNS = (
    "今天就讲到这里",
    "今天就到这里",
    "总的来说",
    "总之",
    "综上所述",
    "所以说",
    "希望大家",
    "让我们",
    "下期再见",
    "下期见",
    "记得点赞",
    "记得关注",
    "谢谢观看",
    "感谢观看",
    "以上就是本期",
)

_HOOK_OPENING_CHARS = 60
_HALF_SENTENCE_TOLERANCE_S = 0.25
#: 相邻时间轴段因帧取整产生的缝/重叠不视为换源跳切。
_CONTINUOUS_BOUNDARY_TOLERANCE_S = 0.25
#: 原声开场证据取词的窗口秒数。
_RAW_OPENING_WINDOW_S = 3.0
_LONG_INTRO_RE = re.compile(r"^long(\d+)-intro$")


def _row(
    reason_code: str,
    *,
    message: str,
    location: str = "",
    fix_hint: str = "",
    evidence: Sequence[str] | None = None,
    quality_level: str = "L1",
    dimension: str | None = None,
    rule_id: str | None = None,
) -> dict[str, Any]:
    level = "L1" if quality_level == "L1" else "L2"
    return {
        "target": TARGET,
        "rule_id": rule_id or reason_code,
        "reason_code": reason_code,
        "layer": _LAYER,
        "dimension": dimension or _DIMENSION.get(reason_code, "Q2"),
        "quality_level": level,
        "severity": "hard" if level == "L1" else "soft",
        "location": location,
        "message": message,
        "fix_hint": fix_hint,
        "evidence": [str(item) for item in (evidence or [])],
        "needs_human": level == "L1",
    }


# ---------------------------------------------------------------------------
# 读取助手：行 → 三态 / 原因码 / 问题单
# ---------------------------------------------------------------------------


def _as_rows(source: Any) -> list[dict[str, Any]]:
    """接受 plan / 方案行 dict / defects 列表，统一取缺陷行。"""
    if source is None:
        return []
    if isinstance(source, PlanData):
        rows = source.defects
    elif isinstance(source, dict):
        rows = source.get("defects") or []
    else:
        rows = source
    return [row for row in rows if isinstance(row, dict)]


def quality_rows(source: Any) -> list[dict[str, Any]]:
    return [row for row in _as_rows(source) if row.get("target") == TARGET]


def state_of_defects(source: Any) -> str:
    """pass / fail / untested。fail 优先于 untested 优先于 pass。"""
    l1 = [
        row
        for row in quality_rows(source)
        if str(row.get("quality_level") or "L1") == "L1"
    ]
    if any(str(row.get("reason_code") or row.get("rule_id") or "") not in UNTESTED_REASONS
           for row in l1):
        return "fail"
    if l1:
        return "untested"
    return "pass"


def state_of(source: Any) -> str:
    return state_of_defects(source)


def reasons_of(source: Any) -> list[str]:
    """L1 原因码列表（含 untested 标记码），保序去重。"""
    seen: list[str] = []
    for row in quality_rows(source):
        if str(row.get("quality_level") or "L1") != "L1":
            continue
        code = str(row.get("reason_code") or row.get("rule_id") or "")
        if code and code not in seen:
            seen.append(code)
    return seen


def issues_of(source: Any) -> list[dict[str, Any]]:
    return quality_rows(source)


def _advisory_off_of(source: Any) -> set[str]:
    if isinstance(source, PlanData):
        snapshot = source.template_policy
    elif isinstance(source, dict):
        snapshot = source.get("template_policy")
    else:
        snapshot = None
    if not isinstance(snapshot, dict):
        return set()
    quality = snapshot.get("quality")
    if not isinstance(quality, dict):
        return set()
    raw = quality.get("advisory_off")
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def _drop_advisory_off(plan: PlanData, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    off = _advisory_off_of(plan)
    if not off:
        return rows
    return [
        row
        for row in rows
        if not (
            str(row.get("quality_level") or "L1") == "L2"
            and str(row.get("reason_code") or row.get("rule_id") or "") in off
        )
    ]


# ---------------------------------------------------------------------------
# 各维度判据（只返回未通过项）
# ---------------------------------------------------------------------------


def _opening_text(plan: PlanData) -> str:
    texts = {item.id: str(item.text or "") for item in plan.narration_texts}
    for segment in plan.timeline:
        if segment.narration_id:
            text = texts.get(segment.narration_id, "")
            if text.strip():
                return text.strip()
    for item in plan.narration_texts:
        text = str(item.text or "").strip()
        if text:
            return text
    return ""


def _opening_negative(text: str) -> bool:
    head = text[:_HOOK_OPENING_CHARS]
    if _OPENING_PREFIX.search(head):
        return True
    return any(pattern in head for pattern in _OPENING_ANY)


def _raw_opening_text(plan: PlanData, material: Any) -> str:
    if not plan.timeline:
        return ""
    first = plan.timeline[0]
    entry = material.get(first.episode_id) if material else None
    if entry is None:
        return ""
    window_end = first.start + _RAW_OPENING_WINDOW_S
    texts = [
        str(seg.text or "").strip()
        for seg in entry.asr
        if seg.end > first.start and seg.start < window_end and str(seg.text or "").strip()
    ]
    return " ".join(texts)


def _hook_power(score_dims: Any) -> float | None:
    if not isinstance(score_dims, dict):
        return None
    raw = score_dims.get("hook_power")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def _policy_of(mode: str) -> mode_vocab.ModePolicy | None:
    try:
        return mode_vocab.policy_of(mode)
    except KeyError:
        return None


def _quality_override(plan: PlanData, key: str) -> Any:
    """从方案冻结的模板质量策略里取值（旧方案无快照/无覆盖 → None）。"""
    snapshot = getattr(plan, "template_policy", None)
    if not isinstance(snapshot, dict):
        return None
    quality = snapshot.get("quality")
    return quality.get(key) if isinstance(quality, dict) else None


def _hook_rows(
    plan: PlanData, material: Any, score_dims: Any
) -> list[dict[str, Any]]:
    policy = _policy_of(plan.mode)
    if policy is not None and not policy.tts:
        opening = _raw_opening_text(plan, material)
        if not opening:
            return []
        if _opening_negative(opening):
            return [
                _row(
                    REASON_HOOK_FAILED,
                    message="原声开场是问候/自介式铺垫，不是冲突或悬念",
                    location="timeline[0]",
                    fix_hint="把最抓人的冲突/悬念原声段提到最前，别从寒暄起剪",
                    evidence=[f"开场 3 秒台词：{opening[:_HOOK_OPENING_CHARS]}"],
                )
            ]
        return []
    opening = _opening_text(plan)
    if not opening:
        return []
    negative = _opening_negative(opening)
    power = _hook_power(score_dims)
    if negative:
        evidence = [f"开场旁白：{opening[:_HOOK_OPENING_CHARS]}"]
        if power is not None:
            evidence.append(f"hook_power={power:g}")
        return [
            _row(
                REASON_HOOK_FAILED,
                message="开场是问候/自介/铺垫，前 3 秒留不住人",
                location="timeline[0]",
                fix_hint="删掉招呼与铺垫，第一句直接抛冲突、反常或悬念",
                evidence=evidence,
            )
        ]
    if power is None:
        return [
            _row(
                REASON_HOOK_UNTESTED,
                message="钩子力评分缺失，开场钩子未测",
                location="timeline[0]",
                fix_hint="重新生成或重试评分以确认开场钩子",
                evidence=[],
            )
        ]
    override = _quality_override(plan, "hook_min_power")
    explicit = (
        float(override)
        if isinstance(override, (int, float)) and not isinstance(override, bool)
        else None
    )
    recommended = explicit if explicit is not None else quality_limits.HOOK_POWER_MIN
    hard_threshold = explicit if explicit is not None else quality_limits.HOOK_HARD_MIN_POWER
    evidence = [f"hook_power={power:g}", f"开场旁白：{opening[:_HOOK_OPENING_CHARS]}"]
    if power < hard_threshold:
        return [
            _row(
                REASON_HOOK_FAILED,
                message=f"开头钩子力评分 {power:g} < {hard_threshold:g}",
                location="timeline[0]",
                fix_hint="重写开场第一句：同时立住「我站谁」与「凭什么」，不复述剧情",
                evidence=evidence,
            )
        ]
    if power < recommended:
        return [
            _row(
                REASON_HOOK_FAILED,
                message=(
                    f"开头钩子力评分 {power:g}，低于建议线 {recommended:g}；"
                    "可强化前 3 秒，但不作为导出硬拦截"
                ),
                location="timeline[0]",
                fix_hint="把「我站谁」（具体的人+处境/赌注）与「凭什么」（预期差）压进第一句",
                evidence=evidence + [f"建议线={recommended:g}", f"强拦线={hard_threshold:g}"],
                quality_level="L2",
                dimension="Q1",
            )
        ]
    return []


def _ending_rows(plan: PlanData) -> list[dict[str, Any]]:
    if not plan.timeline:
        return []
    text = _cta_text(plan)
    if not text.strip():
        return []
    if any(token in text for token in CTA_TOKENS):
        return []
    hit = next((pattern for pattern in _ENDING_PATTERNS if pattern in text), None)
    if hit is None:
        return []
    return [
        _row(
            REASON_ENDING_FAILED,
            message=f"结尾落在总结/升华/口号（「{hit}」），没有停在悬念或落点",
            location="timeline[-1]",
            fix_hint="删掉总结与口号，把结尾停在这场冲突的悬念或情绪高点",
            evidence=[f"结尾文案：{text[:80]}"],
        )
    ]


def _has_contiguous_source_neighbor(
    segments: Sequence[Any],
    index: int,
    cut: float,
    side: str,
) -> bool:
    """该切点是否只是同一源时间轴上的相邻段接缝。

    相邻段即使是 narration/ducked 也不算硬切：导出混音会把原声作为压底床，旁白开口
    只是侧链压低，不会让观众听到台词被剪断。真正的句中切断发生在换集、跳源时间，或
    时间轴首尾没有相邻素材承接时。
    """
    if side == "start":
        if index <= 0:
            return False
        neighbor = segments[index - 1]
        neighbor_boundary = float(neighbor.end)
    else:
        if index + 1 >= len(segments):
            return False
        neighbor = segments[index + 1]
        neighbor_boundary = float(neighbor.start)

    current = segments[index]
    if getattr(neighbor, "episode_id", None) != getattr(current, "episode_id", None):
        return False
    return abs(neighbor_boundary - float(cut)) <= _CONTINUOUS_BOUNDARY_TOLERANCE_S


def _original_rows(
    plan: PlanData, material: Any
) -> list[dict[str, Any]] | None:
    if material is None:
        return None
    tol = _HALF_SENTENCE_TOLERANCE_S
    lines: list[str] = []
    first_index: int | None = None
    segments = list(plan.timeline)
    for index, segment in enumerate(segments):
        if segment.audio != "original":
            continue
        entry = material.get(segment.episode_id)
        if entry is None:
            continue
        for item in entry.asr:
            for cut, side in (
                (segment.start, "start"),
                (segment.end, "end"),
            ):
                if not (item.start + tol < cut < item.end - tol):
                    continue
                if _has_contiguous_source_neighbor(segments, index, cut, side):
                    continue
                if first_index is None:
                    first_index = index
                snippet = str(item.text or "").strip()[:24]
                lines.append(
                    f"第 {index + 1} 段（{segment.start:g}-{segment.end:g}s）"
                    f"切在台词「{snippet}」（{item.start:g}-{item.end:g}s）中间"
                )
                break
    if first_index is None or not lines:
        return []
    return [
        _row(
            REASON_ORIGINAL_INCOMPLETE,
            message="原声段切在台词中间，观众会听到半句话",
            location=f"timeline[{first_index}]",
            fix_hint="把段落边界吸附到台词句首/句尾或停顿处，保留完整回合",
            evidence=lines[:5],
        )
    ]


def _long_intro_rows(plan: PlanData, material: Any) -> list[dict[str, Any]]:
    policy = _policy_of(plan.mode)
    if policy is None or not policy.episode_intros:
        return []
    used_ids = list(dict.fromkeys(seg.episode_id for seg in plan.timeline))
    if not used_ids:
        return []
    texts = {item.id: str(item.text or "").strip() for item in plan.narration_texts}
    evidence: list[str] = []
    if material is not None:
        for episode_id in used_ids:
            entry = material.get(episode_id)
            if entry is None:
                continue
            intro_id = f"long{entry.number}-intro"
            if not texts.get(intro_id):
                evidence.append(f"第 {entry.number} 集缺承接导语（{intro_id}）")
        if not evidence:
            return []
        return [
            _row(
                REASON_LONG_INTRO_MISSING,
                message=f"长剧情有 {len(evidence)} 集缺承接导语，跨集因果接不上",
                location="narration_texts",
                fix_hint="为每集开头补一句承接导语：回扣上集悬念、点出本集冲突",
                evidence=evidence[:6],
            )
        ]
    expected = len(used_ids)
    have = sum(1 for slot_id, text in texts.items() if _LONG_INTRO_RE.match(slot_id) and text)
    if have >= expected:
        return []
    return [
        _row(
            REASON_LONG_INTRO_MISSING,
            message=f"长剧情缺少承接导语：覆盖 {expected} 集，只有 {have} 集导语",
            location="narration_texts",
            fix_hint="为每集开头补一句承接导语：回扣上集悬念、点出本集冲突",
            evidence=[f"导语槽位 {have}/{expected}"],
        )
    ]


def _increment_rows(plan: PlanData) -> list[dict[str, Any]]:
    report = plan.increment
    if not isinstance(report, dict):
        return []
    level = str(report.get("level") or "advisory")
    status = str(report.get("status") or "untested")
    if status == "ok":
        return []
    raw_metrics = report.get("metrics")
    metrics: dict[str, Any] = raw_metrics if isinstance(raw_metrics, dict) else {}
    evidence = [
        f"增量句 {metrics.get('increment_units', 0)} / "
        f"观点清晰度 {metrics.get('viewpoint_clarity', 0)} / "
        f"无依据外部事实 {metrics.get('ungrounded_external_claims', 0)}"
    ]
    for issue in list(report.get("issues") or [])[:3]:
        if isinstance(issue, dict) and issue.get("impact"):
            evidence.append(f"{issue.get('rule', '')}: {issue.get('impact')}")
    fix = "；".join(str(item) for item in report.get("rewrite_hints") or [])
    fix = fix[:120] or "补上基于剧情的分析或主观点，外部事实只引用背景资料包"
    hard = level == "strict" and status == "fail"
    # 对白/对谈模式以原声回合和旁白桥为主：评论型“观点句占比”的 advisory 结果不直接
    # 挂质量警告，避免把角色对话中的我/你、提问密度误当成解说稿缺陷。显式 strict 仍生效。
    if not hard and plan.mode in mode_vocab.DIALOGUE_DRIVEN_MODES:
        return []
    label = "未达标" if hard else ("未检测" if status == "untested" else "待加强")
    return [
        _row(
            REASON_INCREMENT_FAILED,
            message=f"有效增量{label}（{status}）",
            location="narration_texts",
            fix_hint=fix,
            evidence=evidence,
            quality_level="L1" if hard else "L2",
            dimension="Q3",
        )
    ]


def _mode_rows(plan_rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    sources = [
        row
        for row in plan_rows
        if row.get("target") == "mode" and row.get("rule_id")
    ]
    out: list[dict[str, Any]] = []
    l1 = [row for row in sources if row.get("rule_id") in _MODE_L1]
    if l1:
        first = l1[0]
        first_rule = str(first.get("rule_id") or "")
        detail = str(first.get("message") or "模式结构未达标")
        out.append(
            _row(
                REASON_MODE_STRUCTURE,
                message=f"模式结构不合格：{detail}",
                location=str(first.get("location") or ""),
                fix_hint=str(
                    first.get("fix_hint")
                    or "重掷此条，确保证据回合完整、旁白压底让位"
                ),
                evidence=[
                    f"{row.get('rule_id')}: {row.get('message', '')}" for row in l1
                ],
                dimension="Q5" if first_rule == "MODE_LONG_NO_CLOSING_HOOK" else "Q4",
            )
        )
    for rule_id, dimension in _MODE_L2.items():
        matches = [row for row in sources if row.get("rule_id") == rule_id]
        if not matches:
            continue
        first = matches[0]
        out.append(
            _row(
                rule_id,
                rule_id=rule_id,
                dimension=dimension,
                quality_level="L2",
                message=str(first.get("message") or "模式结构建议项"),
                location=str(first.get("location") or ""),
                fix_hint=str(first.get("fix_hint") or ""),
                evidence=[str(row.get("message") or "") for row in matches],
            )
        )
    return out


def _rule_match_rows(
    plan_rows: Sequence[dict[str, Any]],
    *,
    needle: str,
    reason_code: str,
    message: str,
    fix_hint: str,
) -> list[dict[str, Any]]:
    matches = [
        row
        for row in plan_rows
        if row.get("target") != TARGET
        and needle in str(row.get("rule_id") or "").upper()
    ]
    if not matches:
        return []
    first = matches[0]
    return [
        _row(
            reason_code,
            message=message,
            location=str(first.get("location") or ""),
            fix_hint=fix_hint,
            evidence=[f"{row.get('rule_id')}: {row.get('message', '')}" for row in matches],
        )
    ]


# ---------------------------------------------------------------------------
# 写入口
# ---------------------------------------------------------------------------


def _merge(
    plan: PlanData, replace_rules: set[str], new_rows: list[dict[str, Any]]
) -> PlanData:
    kept = [
        row
        for row in plan.defects
        if not (
            row.get("target") == TARGET
            and str(row.get("rule_id") or "") in replace_rules
        )
    ]
    if kept == plan.defects and not new_rows:
        return plan
    return plan.model_copy(update={"defects": [*kept, *new_rows]})


def _hook_replace_rules(plan: PlanData, material: Any) -> set[str]:
    policy = _policy_of(plan.mode)
    if policy is not None and not policy.tts and material is None:
        return set()
    return {REASON_HOOK_FAILED, REASON_HOOK_UNTESTED}


def apply(
    plan: PlanData,
    *,
    material: Any = None,
    score_dims: Any = None,
    episodes: Sequence[str] | None = None,
) -> PlanData:
    """在当前 defects 上重新评估能判的质量维度（幂等；retell 行保留）。"""
    replace: set[str] = set()
    rows: list[dict[str, Any]] = []

    hook_rules = _hook_replace_rules(plan, material)
    if hook_rules:
        replace |= hook_rules
        rows.extend(_hook_rows(plan, material, score_dims))

    # 综合分行只在评分回写入口生成；全量重评时先清旧行，避免保留上一版分数结论。
    replace.add(REASON_SCORE_LOW)

    replace |= {REASON_ENDING_FAILED, REASON_RHYTHM_STAGNANT}
    rows.extend(_ending_rows(plan))
    rows.extend(
        rhythm_rows(
            plan,
            _policy_of(plan.mode),
            reason_code=REASON_RHYTHM_STAGNANT,
            row_factory=_row,
        )
    )

    original = _original_rows(plan, material)
    if original is not None:
        replace.add(REASON_ORIGINAL_INCOMPLETE)
        rows.extend(original)

    replace.add(REASON_LONG_INTRO_MISSING)
    rows.extend(_long_intro_rows(plan, material))

    replace |= {REASON_MODE_STRUCTURE, *_MODE_L2}
    rows.extend(_mode_rows(plan.defects))

    replace |= {REASON_FABRICATION}
    rows.extend(
        _rule_match_rows(
            plan.defects,
            needle="FABRICATION",
            reason_code=REASON_FABRICATION,
            message="文案疑似编造了转写外的人名/事件",
            fix_hint="删掉转写里没有出现的人名与事件，只讲台词里真有的事",
        )
    )

    replace |= {REASON_INCREMENT_FAILED}
    if isinstance(plan.increment, dict):
        rows.extend(_increment_rows(plan))
    else:
        rows.extend(
            _rule_match_rows(
                plan.defects,
                needle="INCREMENT",
                reason_code=REASON_INCREMENT_FAILED,
                message="本片没有提供超出原片的新信息（有效增量不足）",
                fix_hint="补上原片没说清的因果/人物动机/背景关系，别只把原片复述一遍",
            )
        )
    replace -= _RETELL_RULES
    return _merge(plan, replace, _drop_advisory_off(plan, rows))


def apply_hook(plan: PlanData, score_dims: Any) -> PlanData:
    """评分回写后只重评开场钩子（Q1），其余质量行原样保留。"""
    policy = _policy_of(plan.mode)
    if policy is not None and not policy.tts:
        return plan
    replace = {REASON_HOOK_FAILED, REASON_HOOK_UNTESTED}
    return _merge(plan, replace, _hook_rows(plan, None, score_dims))


def mark_score_unavailable(plan: PlanData) -> PlanData:
    """评分调用失败时的留痕把钩子未测行改记为 score_unavailable。

    与「从未评分」（没配 LLM、生成时还没有分数）分开：这是基础设施故障
    （限流/超时/网络/额度），不是内容不合格——导出守卫对这类默认放行（fail-open），
    方案卡上仍标「评分缺失，质量未验证」。
    """
    policy = _policy_of(plan.mode)
    if policy is not None and not policy.tts:
        return plan
    return _merge(
        plan,
        {REASON_HOOK_UNTESTED, REASON_HOOK_FAILED, REASON_SCORE_UNAVAILABLE},
        [
            _row(
                REASON_SCORE_UNAVAILABLE,
                message="方案评分调用失败（限流/超时/网络）——质量未验证，可照常出片",
                location="score",
                fix_hint="等模型服务恢复后重试评分即可；本方案不会被质量门拦下",
                quality_level="L1",
                dimension="Q1",
            )
        ],
    )


def _retell_evidence(report: Any) -> list[str]:
    evidence: list[str] = []
    reasons = list(getattr(report, "reasons", []) or [])
    for reason in reasons:
        evidence.append(f"复述卡点：{reason}")
    for item in list(getattr(report, "confusions", []) or [])[:4]:
        if not isinstance(item, dict):
            continue
        note = str(item.get("note") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if note and quote:
            evidence.append(f"{note}（原句：{quote[:40]}）")
        elif note:
            evidence.append(note)
    return evidence


def mark_retell(
    plan: PlanData,
    *,
    passed: bool | None,
    report: Any = None,
    evidence: Sequence[str] | None = None,
) -> PlanData:
    """记录复述质检结论：True 清掉旧行，False 落 L1 失败，None 落 untested。"""
    if passed is True:
        return _merge(plan, set(_RETELL_RULES), []).model_copy(
            update={"retell_passed": True}
        )
    if passed is False:
        rows = [
            _row(
                REASON_RETELL_FAILED,
                message="复述测试未通过：无上下文观众听不懂或记不住这条剧情",
                location="narration_texts",
                fix_hint="按复述卡点重写：先交代人物关系与目标，再推进冲突",
                evidence=list(evidence) if evidence else _retell_evidence(report),
            )
        ]
        return _merge(plan, set(_RETELL_RULES), rows).model_copy(
            update={"retell_passed": False}
        )
    rows = [
        _row(
            REASON_RETELL_UNTESTED,
            message="复述质检未运行，可懂性未测",
            location="narration_texts",
            fix_hint="检查 LLM 配置后重新质检，或人工确认后再强制导出",
            evidence=[],
        )
    ]
    return _merge(plan, set(_RETELL_RULES), rows).model_copy(
        update={"retell_passed": None}
    )


def mark_retell_run(plan: PlanData, *, report: Any, enabled: bool = True) -> PlanData:
    """按「开关 + 本次裁判报告」落复述结论的便捷入口（生成链用）。"""
    if not enabled:
        return plan
    return mark_retell(
        plan, passed=None if report is None else bool(getattr(report, "passed", False)),
        report=report,
    )


def reconcile_final_script_defects(
    plan: PlanData,
    defects: Sequence[dict[str, Any]],
    *,
    only_if_refreshable: bool = False,
) -> list[dict[str, Any]]:
    """按最终文案替换编剧初稿阶段的纯文本建议，避免按旧稿警告新稿。"""
    old_rows = list(defects)
    has_refreshable = any(
        row.get("target") == "script"
        and row.get("rule_id") in narration_audit.FINAL_COPY_REFRESH_RULES
        for row in old_rows
    )
    if only_if_refreshable and not has_refreshable:
        return old_rows

    texts = [str(item.text or "") for item in plan.narration_texts]
    if not any(text.strip() for text in texts):
        # 空稿是更上游的结构/写稿失败；不能用空终稿把旧稿诊断全部抹掉。
        return old_rows
    fresh = narration_audit.final_copy_defect_rows(
        texts,
        dialogue_driven=plan.mode in mode_vocab.DIALOGUE_DRIVEN_MODES,
    )
    kept = [
        row
        for row in old_rows
        if not (
            row.get("target") == "script"
            and row.get("rule_id") in narration_audit.FINAL_COPY_REFRESH_RULES
        )
    ]
    return [*kept, *fresh]


def _hidden_dialogue_advisory_increment(
    plan: PlanData, row: dict[str, Any]
) -> bool:
    if plan.mode not in mode_vocab.DIALOGUE_DRIVEN_MODES:
        return False
    if row.get("target") != TARGET:
        return False
    if row.get("reason_code") != REASON_INCREMENT_FAILED:
        return False
    # L1 只可能来自显式 strict fail；用户主动开严格档时仍要展示。
    return row.get("quality_level") != "L1"


def reconcile_read_defects(
    plan: PlanData, defects: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """读时降噪：只做确定性视图修正，不回写数据库。"""
    reconciled = reconcile_final_script_defects(
        plan, defects, only_if_refreshable=True
    )
    return [
        row
        for row in reconciled
        if not _hidden_dialogue_advisory_increment(plan, row)
    ]


def _refresh_final_script_rows(plan: PlanData) -> PlanData:
    defects = reconcile_final_script_defects(plan, plan.defects)
    if defects == plan.defects:
        return plan
    return plan.model_copy(update={"defects": defects})


def finalize(
    plan: PlanData,
    *,
    material: Any = None,
    episodes: Sequence[str] | None = None,
) -> PlanData:
    """生成链收口：先刷新终稿文本建议，再跑模式审查和质量门。"""
    from dramaclip.engines.narration import mode_audit

    refreshed = _refresh_final_script_rows(plan)
    audited = mode_audit.apply(refreshed, material=material, episodes=episodes)
    return apply(audited, material=material)


def text_signature(plan: PlanData) -> str:
    """解说正文指纹评分写回时记进 score_dims['_text_sig']。

    读时比对：指纹不一致 = 评分是旧稿的 → 分数过期（界面标 score_stale，不拿过期分
    做硬拦截）。只取 narration_texts 的正文，声口/时间轴字段变了不算改稿。
    """
    body = "\n".join(str(item.text or "").strip() for item in plan.narration_texts)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]
