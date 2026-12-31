"""多稿竞争：同一角度产多稿、全部过既有评审、取最优落库，其余只进 trace。

与既有机制的分工：

- 复述重写（flows.narration）与增量重写（increment_gate）是「不合格 → 修一次」的
  修复循环；本模块是正向能力——写稿本身多产几份候选，让评审从候选里挑，而不是
  只对唯一一稿打分。评审设施（复述闸 / 质量门 / 终评）全部复用，零新门禁。
- 规则编排模式（builder 纯函数，同输入同输出）参与竞争没有意义，`raceable` 把
  它们排除；多稿只对 LLM 写稿链（剧本链 + 逐槽填词链）生效。

择优信号是确定性三键：grade 三态 → L1 缺陷数 → 缺陷总数，并列保首稿（确定性，
便于回归与复现）。终评六维分数在批尾才产生，不参与本层择优。
"""

from __future__ import annotations

from collections.abc import Callable

from dramaclip.engines.narration import mode_vocab, quality_gate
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


def best_of(drafts: list[PlanData]) -> tuple[PlanData, int]:
    """返回 (最优稿, 下标)。并列保首稿：择优必须确定性，回归与复现才站得住。"""
    if not drafts:
        raise ValueError("多稿竞争没有任何候选稿")
    best = 0
    best_key = _key(drafts[0])
    for index in range(1, len(drafts)):
        candidate = _key(drafts[index])
        if candidate > best_key:
            best, best_key = index, candidate
    return drafts[best], best


def _summary(label: str, index: int, plan: PlanData) -> str:
    return f"{label} 第{index + 1}稿 grade={grade(plan)}，缺陷 {len(plan.defects)} 项"


def race(
    build: Callable[[], PlanData],
    n: int,
    *,
    label: str,
    log: Callable[[str, str], None],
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
    winner, index = best_of(drafts)
    if len(drafts) > 1:
        log("info", f"{label} 多稿竞争：{len(drafts)} 稿取第 {index + 1} 稿")
    return winner, index
