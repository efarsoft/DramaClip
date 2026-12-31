"""多稿竞争：同一角度产多稿、全部过既有评审、取最优落库，其余只进 trace。

与既有机制的分工：

- 复述重写（flows.narration）与增量重写（increment_gate）是「不合格 → 修一次」的
  修复循环；本模块是正向能力——写稿本身多产几份候选，让评审从候选里挑，而不是
  只对唯一一稿打分。评审设施（复述闸 / 质量门 / 终评）全部复用，零新门禁。
- 规则编排模式（builder 纯函数，同输入同输出）参与竞争没有意义，`raceable` 把
  它们排除；多稿只对 LLM 写稿链（剧本链 + 逐槽填词链）生效。

择优信号：grade 三态 → 六维总分 → L1 缺陷数 → 缺陷总数，并列保首稿（确定性，
便于回归与复现）。稿数 >1 且给了 settings 时，用一次批量六维评分（每角度多 1 次
LLM 调用）作为同 grade 内的次级键；评分失败或缺分回退确定性三键。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from dramaclip.engines.narration import mode_vocab, quality_gate, variant_scoring
from dramaclip.engines.narration.conversion import grade
from dramaclip.engines.narration.models import PlanData
from dramaclip.infra import config

SETTINGS_KEY = "narration.drafts_per_variant"
#: 成本硬顶见 MAX_DRAFTS：token 随稿数线性增长，走用户自带 Key。
MAX_DRAFTS = 3

_GRADE_RANK = {"ready": 2, "needs_review": 1, "draft": 0}


def drafts_per_variant(settings: dict[str, str] | None) -> int:
    """读取多稿数；缺失/非法回退 config 默认值，越界钳到 [1, MAX_DRAFTS]。"""
    raw = config.get_int(settings or {}, SETTINGS_KEY)
    return max(1, min(MAX_DRAFTS, int(raw)))


def raceable(mode: str) -> bool:
    """该模式的写稿是否值得竞争：LLM 写稿链成立，纯规则编排（同输入同输出）不成立。"""
    policy = mode_vocab.policy_of(mode)
    return policy.script_driven or mode in mode_vocab.SLOT_FILLED_MODES


def _l1_fails(plan: PlanData) -> int:
    """L1 且非「未测标记」的缺陷数：未测（评分/复述没跑成）不算稿的错。"""
    rows = quality_gate.quality_rows(plan.defects)
    return sum(
        1
        for row in rows
        if str(row.get("quality_level") or "L1") == "L1"
        and str(row.get("reason_code") or row.get("rule_id") or "")
        not in quality_gate.UNTESTED_REASONS
    )


def _key(plan: PlanData) -> tuple[int, int, int]:
    """择优键：grade 三态优先（渲得出 > 待复核 > 坏稿），其后比 L1 数、缺陷总数。"""
    return (_GRADE_RANK.get(grade(plan), 0), -_l1_fails(plan), -len(plan.defects))


def _score_at(scores: Mapping[int, float] | Sequence[float | None], index: int) -> float | None:
    if isinstance(scores, Mapping):
        value = scores.get(index)
    else:
        value = scores[index] if index < len(scores) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _totals(
    count: int, scores: Mapping[int, float] | Sequence[float | None] | None
) -> list[float] | None:
    """整齐的全稿分数才用于择优；缺任一稿返回 None（回退确定性三键）。"""
    if scores is None:
        return None
    totals = [_score_at(scores, index) for index in range(count)]
    if any(value is None for value in totals):
        return None
    return [float(value) for value in totals if value is not None]


def _rank_key(
    plan: PlanData, score: float | None
) -> tuple[int, float, int, int] | tuple[int, int, int]:
    base = _key(plan)
    if score is None:
        return base
    return (base[0], score, base[1], base[2])


def best_of(
    drafts: list[PlanData],
    scores: Mapping[int, float] | Sequence[float | None] | None = None,
) -> tuple[PlanData, int]:
    """返回 (最优稿, 下标)。并列保首稿：择优必须确定性，回归与复现才站得住。

    scores 给出每稿六维总分时，作为同 grade 内的首要次级键；不全则忽略。
    """
    if not drafts:
        raise ValueError("多稿竞争没有任何候选稿")
    totals = _totals(len(drafts), scores)
    best = 0
    best_key = _rank_key(drafts[0], totals[0] if totals else None)
    for index in range(1, len(drafts)):
        candidate = _rank_key(drafts[index], totals[index] if totals else None)
        if candidate > best_key:
            best, best_key = index, candidate
    return drafts[best], best


def _score_drafts(
    drafts: list[PlanData], label: str, settings: dict[str, str], log: Callable[[str, str], None]
) -> list[float | None] | None:
    """一次批量六维评分取各稿总分；任何失败返回 None 由调用方回退三键择优。"""
    rows = [
        {"id": f"draft{index}", "angle": label, "plan_data": draft.model_dump()}
        for index, draft in enumerate(drafts)
    ]
    try:
        scored = variant_scoring.score_variants(rows, settings)
    except Exception as exc:  # noqa: BLE001 - 评分是增益不是依赖：失败退回确定性择优
        log("warning", f"{label} 六维评分跳过（回退确定性择优）：{str(exc)[:120]}")
        return None
    return [
        (scored.get(f"draft{index}") or {}).get("total") for index in range(len(drafts))
    ]


def _summary(label: str, index: int, plan: PlanData) -> str:
    return f"{label} 第{index + 1}稿 grade={grade(plan)}，缺陷 {len(plan.defects)} 项"


def race(
    build: Callable[[], PlanData],
    n: int,
    *,
    label: str,
    log: Callable[[str, str], None],
    settings: dict[str, str] | None = None,
) -> tuple[PlanData, int]:
    """产 n 稿并择优。首稿失败原样上抛（与单稿行为一致）；后续稿失败只跳过。

    全部失败时上抛首个异常——调用方的「单条方案失败不中断兄弟」处理照旧生效。
    """
    count = max(1, int(n))
    drafts: list[PlanData] = []
    first_exc: Exception | None = None
    for index in range(count):
        try:
            drafts.append(build())
        except Exception as exc:  # noqa: BLE001 - 单稿失败不废掉整场竞争
            if first_exc is None:
                first_exc = exc
            log("warning", f"{label} 第{index + 1}稿生成失败：{str(exc)[:120]}")
            continue
        log("info", _summary(label, index, drafts[-1]))
    if not drafts:
        assert first_exc is not None
        raise first_exc
    totals = None
    if len(drafts) > 1 and settings is not None:
        totals = _totals(len(drafts), _score_drafts(drafts, label, settings, log))
        if totals is None:
            log("warning", f"{label} 六维评分不全，回退 grade/缺陷择优")
    winner, index = best_of(drafts, totals)
    if len(drafts) > 1:
        log("info", f"{label} 多稿竞争：{len(drafts)} 稿取第 {index + 1} 稿")
    return winner, index
