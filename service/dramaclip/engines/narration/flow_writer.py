"""整篇叙事试验线（v0.2.6 第二批 W6）：自由文本解说 → 锚定台词引用 → 确定性铺轴。

与剧本驱动链（scriptwriter.write_script_episodes，LLM 直接产时间轴 JSON）的差异：
创意调用**零机械约束**——不产时间戳、不管画面窗口、无字数帽，只交「一句解说 +
一句它所依据的原文台词」的列表；画面落点由确定性对齐铺轴完成（quote 定位转写
段）。这是 2026-11-17 成片质量诊断的落地形态：创意面只剩正向指导，机械精度
全部移交确定性工序（行业共识：约束分层）。

对齐口径：quote 从转写台词行里一字不差摘录（LLM 锚定纪律）→ 精确子串定位 →
失配走 difflib 模糊（阈值 0.55）→ 仍失配视为无锚句（沿用上一句的集与光标续写）。
铺轴产物是与剧本链同形的 Script → **原封复用** build_from_script_episodes 铺轴
（台词边界吸附/镜头切点外扩/近邻衔接/CTA 尾铺全继承），下游合成渲染零改动。

A/B：settings ``narration.flow_style=1`` 时 dialogue_narration 走本线，与槽位制
（默认）天然成对照组。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from dramaclip.engines.llm_trace import dump_trace, set_prompt_key
from dramaclip.engines.narration import audit as narration_audit
from dramaclip.engines.narration import diversity, variant_scoring
from dramaclip.engines.narration.candidates import (
    Candidate,
    candidates_from_inputs,
    min_score_from_settings,
)
from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.flow_place import place_flow
from dramaclip.engines.narration.flow_prompt import build_flow_request
from dramaclip.engines.narration.retell import retell_check
from dramaclip.engines.narration.scriptwriter import Script
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.semantic.llm_client import (
    LlmClient,
    LlmResponseFormatError,
    LlmUnavailable,
)
from dramaclip.engines.tts.emotion import normalize_emotion

logger = logging.getLogger(__name__)

SCRIPT_LLM_TIMEOUT_S = 600.0
_MAX_ATTEMPTS = 3
_RETRY_BACKOFF_S = (15.0, 30.0)
_MIN_BODY_LINES = 4  # 正文句数下限（防退化，同剧本链段数下限纪律）
_JUDGE_REJECT_BELOW = 7.0  # 六维评审总分低于此值触发重掷；7.0~8.0 只记批注不拒
_JUDGE_NOTE_BELOW = 8.0  # 批注线：≥8.0 干净采纳
_HOOK_POWER_MIN = 7.0  # 钩子力低于此值定向重写一次开场钩子（不改正文）
_MAX_SEMANTIC_REJECTS = 2  # 语义类拒稿（避重/复述/评审）共享预算；audit 硬闸独立
_MAX_HIGHLIGHTS = 4  # 强拍标注确定性上限：全标 true 就退化成「拍拍都停」
#: 回喂给模型的软规则白名单——只挑「改一句能修、且不与选段表冲突」的。
#: 其余 20 条 soft 只留账：密度/配额类改一句修不了，人工清单类（跨集桥接）不是违规。
#: 故意**不含** FUND_NO_INVENTED_ANCHOR / FUND_PERSON_CONSISTENT：这两条刚修过误报
#: （转写里真有的数字、引号内的台词），先跑一轮看误报是否真的没了，再决定回喂。
_SOFT_FEEDBACK_RULES = frozenset(
    {
        "STRUCT_EPISODE_JUMP",  # 跳集：表里有相邻集可补，改一句就能修
        "NARR_EMOTION_BEAT",  # 连续 6 段无情绪落点：关键转折补一处动作/体感
        "STRUCT_CTA_THREE_PART",  # CTA 导看不全：补行动或悬念
    }
)
#: 按号链上**不拒稿**的两条 hard：时间上界与同集不重叠。这两条的结果由落位
#: （`flow_place`，我们自己的代码）决定，模型只给号和字——它重写一百遍也改不动
#: 一个时间码。拒稿只会白烧一轮；真正的信号是「落位有 bug」，所以记账 + 报错，
#: 让它进日志与 trace，而不是进模型的下一轮意见。引文链时间由模型给，照旧拒稿。
_PLACEMENT_OWNED_HARD = frozenset({"STRUCT_TIME_BOUNDS", "STRUCT_NON_OVERLAP"})
_RETELL_FIX_BY_ISSUE = {
    # 复述缺口 → 修订指令（缺口分类处置：先删和拆，不是补——重写纪律）
    "unclear": "这句没讲明白：把指代和因果写直白",
    "persona_mix": "人物记混：首次出现处点名身份，后文指代换成具体的人",
    "dense": "信息太密：删次要信息或拆成两句，优先删不加解释",
    "boring": "流水账走神：这段前面补一个具体的悬念钩子",
    "jump": "跳接突兀：补一句时间/地点/因果路标",
}

class FlowLine(BaseModel):
    """整篇线的一句：解说文本 + 它所依据的原文台词引用（锚）+ 强拍标记。

    `no`（S4）是候选段号：给了号就以候选段的真实起止铺轴，不再靠引文模糊对齐、
    也不再按估算时长外推窗口——那条链上「锚不到就顺延挪集」「估算差半句」两个
    老毛病都出自这里。
    """

    quote: str = ""
    text: str = ""
    highlight: bool = False
    no: int | None = None
    #: 语气档（可选）：模型写这句话时自己带着的语气，不确定就留空＝平实叙述。
    #: 解析层过 `emotion.normalize_emotion`，非法值丢弃（见 `_line_fields`）。
    emo: str = ""


class HookLine(FlowLine):
    """开场钩子行：可带一个备选候选（首选无效时接管，多候选挑优）。"""

    alt: FlowLine | None = None


class FlowScript(BaseModel):
    """整篇产物：开场句 + 正文句列 + 结尾引导句。数字中文化出口单一收口。"""

    hook: HookLine
    segments: list[FlowLine] = Field(default_factory=list)
    cta: FlowLine = Field(default_factory=FlowLine)

    def all_lines(self) -> list[FlowLine]:
        extra = [self.hook.alt] if self.hook.alt is not None else []
        return [self.hook, *extra, *self.segments, self.cta]


def _script_as_plan_like(script: Script) -> dict[str, Any]:
    """Script → 六维评审的 plan_data 形状（format_variant 只认 narration_texts）。"""
    texts = [script.hook, *(seg.text for seg in script.segments), script.cta]
    return {"narration_texts": [{"text": t} for t in texts if t.strip()]}


def _clamp_highlights(flow: FlowScript) -> int:
    """强拍标注确定性钳制：LLM 遵从率不稳（全标 true 就退化成拍拍都停），
    超上限按句序保留前 N 个——prompt 说不算数，代码兜底才算数。返回裁剪数。"""
    kept = 0
    clamped = 0
    for line in flow.segments:
        if line.highlight:
            kept += 1
            if kept > _MAX_HIGHLIGHTS:
                line.highlight = False
                clamped += 1
    return clamped


@dataclass(frozen=True)
class _GateOutcome:
    """语义闸链的裁决：rejected=True 时 feedback 已写进 attempts，主循环进下一轮。"""

    rejected: bool
    rejected_by: str


def _parse_and_layout(
    raw: Any,
    episode_inputs: list[dict[str, Any]],
    candidates: list[Candidate] | None = None,
) -> tuple[Script, list[dict[str, Any]], int, int, list[int]]:
    """一轮响应的解析+铺轴。形状失败向上抛（主循环统一记 attempts）。

    返回 (script, 超预算明细, 同锚去重数, 强拍裁剪数, 无效候选号)。"""
    if not isinstance(raw, dict):
        raise ValueError("响应不是 JSON 对象")
    hook_raw = raw.get("hook") or {}
    cta_raw = raw.get("cta") or {}
    segs_raw = raw.get("segments") or []
    if not isinstance(segs_raw, list) or len(segs_raw) < _MIN_BODY_LINES:
        count = len(segs_raw) if isinstance(segs_raw, list) else 0
        raise ValueError(f"正文句数不足：{count}")
    flow = FlowScript(
        hook=_hook_line(hook_raw),
        segments=[_line_fields(item) for item in segs_raw],
        cta=_line_fields(cta_raw),
    )
    for line in flow.all_lines():
        line.text = repair_narration(line.text.strip())
    clamped = _clamp_highlights(flow)
    script, overs, deduped, invalid_nos = place_flow(flow, episode_inputs, candidates)
    return script, overs, deduped, clamped, invalid_nos


def _add_feedback(attempts: list[dict[str, Any]], items: list[str]) -> None:
    """反馈**追加**不覆盖。

    实测稿里段号反馈（invalid_nos）先写进去，随后任何一道闸拒稿都是
    ``attempts[-1]["rewrite_feedback"] = [...]`` 整段赋值——段号反馈被覆盖，
    等于没告诉过模型。改成追加去重，多条意见才能同时到达下一轮。
    """
    bucket: list[str] = attempts[-1].setdefault("rewrite_feedback", [])
    for item in items:
        if item not in bucket:
            bucket.append(item)


def _is_format_failure(exc: BaseException) -> bool:
    """模型可达但输出无法按结构化契约解析（区别于网络/限流/截断/额度）。

    这类失败退避等待没有意义，下一轮应立即带上明确的格式/字段纠错反馈。
    截断（LlmLengthExceeded）、额度、上下文溢出等虽是 LlmUnavailable，但不是
    格式问题，仍走原退避/上层熔断路径。
    """
    return isinstance(
        exc,
        (LlmResponseFormatError, ValidationError, ValueError, TypeError, KeyError),
    )


def _format_failure_feedback(exc: BaseException) -> list[str]:
    """把结构化解析失败转成下一轮可执行的纠错指令。

    不回拼 ``str(exc)``：格式异常里带模型自己输出的大段散文，原样喂回只会强化
    错误写法；只给确定的结构要求与 pydantic 字段级短错误。
    """
    if isinstance(exc, LlmResponseFormatError):
        return [
            "上一轮没有返回可解析的 JSON（可能直接输出了解说正文）。"
            "本轮只输出系统约定的单个 JSON 对象，不要解说正文、Markdown 代码围栏"
            "或任何解释文字；字段与选段编号严格按选段表。"
        ]
    if isinstance(exc, ValidationError):
        details: list[str] = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(part) for part in err.get("loc", ())) or "根对象"
            details.append(f"{loc} {err.get('msg', '')}".strip())
        return [
            "上一轮 JSON 字段不符合约定："
            + "；".join(details)
            + "。请严格按系统约定的字段名、类型和嵌套结构输出。"
        ]
    return [
        f"上一轮返回的 JSON 结构不符合约定（{type(exc).__name__}）。"
        "请严格按系统约定的字段输出，不要新增、缺失或嵌套错关键字段，"
        "选段编号必须来自选段表。"
    ]


def _terminal_flow_error(tail: dict[str, Any]) -> str:
    """三轮耗尽后的用户可见错误：短、可行动，不把整段模型输出/原始 dict 拼进来。"""
    prefix = f"整篇线 {_MAX_ATTEMPTS} 轮未产出合格解说"
    if tail.get("error_kind") == "format":
        return (
            prefix
            + "：模型连续未按约定的 JSON 结构返回。这通常是当前文案模型的结构化"
            "输出能力不足，建议在引擎中心切换更强的文案模型后重试；原始返回已记入"
            "任务诊断日志。"
        )
    reason = tail.get("rejected") or tail.get("error") or tail.get("rejected_by") or "未知原因"
    reason = " ".join(str(reason).split())
    if len(reason) > 200:
        reason = reason[:200] + "…"
    return f"{prefix}（最后状态：{reason}）"


def _jump_feedback(script: Script, candidates: list[Candidate] | None) -> str | None:
    """跳集意见：只有选段表里**真有中间集**时才给。

    实测稿（flow_1210_095551）里模型从第 1 集直接跳到第 3 集——但那一轮的选段表
    根本没有第 2 集的段，它选不到相邻集；这是编排层没给，喂回去只会让它在做不到
    的事上反复重写。表里有中间集才提「优先取相邻集」。
    """
    episodes = [int(seg.episode) for seg in script.segments]
    available = {c.episode_number for c in (candidates or [])}
    for a, b in zip(episodes, episodes[1:], strict=False):
        if abs(b - a) <= 1:
            continue
        lo, hi = min(a, b), max(a, b)
        between = sorted(ep for ep in available if lo < ep < hi)
        if between:
            names = "、".join(f"第{ep}" for ep in between)
            return (
                f"- 段从第{a}集直接跳到第{b}集：选段表里{names}集有可用段，优先取相邻集；"
                "确要跳集，前一段尾必须把跨集因果说破"
            )
    return None


def _soft_notes(
    soft_fails: list[Finding], script: Script, candidates: list[Candidate] | None
) -> list[str]:
    """软规则回喂：只挑「改一句能修、且不与选段表冲突」的那几条。

    实测稿里 6 条 soft 违规三轮一字不变地重复——规则都教过、每条都自带
    ``prompt_quote``，但从不进反馈，模型没有第二次机会知道自己在犯。
    """
    notes: list[str] = []
    for finding in soft_fails:
        if finding.rule_id not in _SOFT_FEEDBACK_RULES:
            continue
        if finding.rule_id == "STRUCT_EPISODE_JUMP":
            note = _jump_feedback(script, candidates)
            if note:
                notes.append(note)
            continue
        notes.append(
            f"- 规则 {finding.rule_id}：{finding.message}"
            f"（{finding.prompt_quote or '按规则修正'}）"
        )
    return notes


def _audit_hard(
    attempts: list[dict[str, Any]],
    script: Script,
    transcript: list[dict[str, Any]],
    durations: dict[int, float],
    prior_texts: list[str] | None,
    *,
    by_number: bool = False,
) -> tuple[list[Finding], list[Finding]]:
    """规则审查：结论写进 attempts，返回 (要拒稿的 hard 违例, soft 违例)。

    按号链上时间/重叠两条由落位决定（见 `_PLACEMENT_OWNED_HARD`），只记账不拒稿。
    """
    report = narration_audit.audit_script(
        script, transcript, episode_durations=durations, prior_texts=prior_texts
    )
    hard_all = [f for f in report.findings if f.severity == "hard" and not f.passed]
    placement = (
        [f for f in hard_all if f.rule_id in _PLACEMENT_OWNED_HARD] if by_number else []
    )
    hard_fails = [f for f in hard_all if f not in placement]
    soft_fails = [f for f in report.findings if f.severity == "soft" and not f.passed]
    attempts[-1]["audit"] = {
        "hard": [f.rule_id for f in hard_fails],
        "soft": [f.rule_id for f in soft_fails],
    }
    if placement:
        attempts[-1]["audit"]["placement"] = [f.rule_id for f in placement]
        logger.error(
            "落位产出违反时间/重叠硬规则（模型改不了，查 flow_place）：%s",
            "；".join(f"{f.rule_id}: {f.message}" for f in placement),
        )
    if hard_fails:
        attempts[-1]["audit_quotes"] = [f.prompt_quote or "" for f in hard_fails]
        attempts[-1]["audit_details"] = [
            f"{f.message}（{f.fix_hint or '按规则修正'}）" for f in hard_fails
        ]
        _add_feedback(
            attempts,
            [
                f"- 规则 {rule}：{detail}"
                for rule, detail in zip(
                    attempts[-1]["audit_quotes"],
                    attempts[-1]["audit_details"],
                    strict=True,
                )
            ],
        )
    return hard_fails, soft_fails


def _position_notes(overs: list[dict[str, Any]]) -> list[str]:
    """位置兜底的意见（B）：告诉模型哪句被挪了/丢了，下一轮别再犯。

    只说**已经发生的事**——不要求它「必须收短」，因为收短会删事实；
    给它两条出路：收短，或者换一个更长的段。
    """
    notes: list[str] = []
    for item in overs:
        kind = item.get("kind", "over")
        if kind == "dropped":
            notes.append(
                f"- 「{item['text']}…」哪里都放不下（最后一集已到集尾），这句被丢掉了："
                "把它并进相邻一句，或整句删掉，别再单独写一句"
            )
        elif kind == "degraded":
            notes.append(
                f"- 「{item['text']}…」比第 {item['no']} 段画面长（估算 {item['est_s']}s / "
                f"窗 {item['avail_s']}s），已挪到上一段之后、位置对不上画面：收短到 "
                f"{item['target_chars']} 字左右，或换一个更长的段"
            )
    return notes


def _position_gate(
    attempts: list[dict[str, Any]],
    overs: list[dict[str, Any]],
    *,
    semantic_left: bool,
    by_number: bool,
) -> _GateOutcome | None:
    """位置兜底闸（B，业主 2026-12-10 裁决）：按号链不再拒稿，只记账+搭便车反馈。

    旧预算闸「超窗 → 拒稿让模型收短」实测三处失灵：模型不会算字数（4.4s 的窗写
    28 字）、最后一轮 ``semantic_left`` 为假时超窗句照样带批注进成片（实测稿那
    2 条就是这么进去的）、收短会删事实。按号链的句子在落位时已经借空隙/降级/
    弃段，这里只把位置意见写进反馈——只要后面任何一道闸拒稿，下一轮就能看到。
    引文链没有候选表、无从借空隙，保留拒稿。
    """
    attempts[-1]["budget_overs"] = overs
    if not overs or not semantic_left:
        return None
    if by_number:
        _add_feedback(attempts, _position_notes(overs))
        return None
    attempts[-1]["rejected_by"] = "budget"
    _add_feedback(
        attempts,
        [
            f"- 「{item['text']}…」估算 {item['est_s']}s，画面窗只有 "
            f"{item['avail_s']}s（约 {item['target_chars']} 字）——收短到 "
            f"{item['target_chars']} 字左右，删修饰不删事实"
            for item in overs
        ],
    )
    return _GateOutcome(rejected=True, rejected_by="budget")


def _hook_power_of(verdict: dict[str, Any]) -> float | None:
    dims = verdict.get("dims")
    raw = dims.get("hook_power") if isinstance(dims, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)

def _run_semantic_gates(
    attempts: list[dict[str, Any]],
    script: Script,
    overs: list[dict[str, Any]],
    *,
    past_copies: list[str] | None,
    retell_on: bool,
    judge_on: bool,
    settings: dict[str, str] | None,
    trace_path: Path | None,
    llm: LlmClient,
    semantic_left: bool,
    by_number: bool = False,
) -> _GateOutcome:
    """语义闸链（顺序：跨片避重 → 位置兜底 → 复述 → 六维评审）。

    各闸的批注/记录**无条件写进 attempts**（观测面不缺账），拒稿只在
    ``semantic_left`` 时发生（最后一轮强制采纳带批注——软信号不挡片）。
    返回裁决；rejected=True 时主循环消耗一次语义预算。
    """
    # 跨片避重闸（W9）：与近期成稿 3-gram 过似 → 换表达重写（prompt 已注入
    # <past_copy> 基准，闸是验收兜底——两层缺一不可）。
    if past_copies:
        draft_text = "\n".join(seg.text for seg in script.segments)
        if diversity.too_similar(draft_text, past_copies):
            attempts[-1]["diversity_overlapped"] = True
            if semantic_left:
                attempts[-1]["rejected_by"] = "diversity"
                _add_feedback(
                    attempts,
                    [
                        "- 与近期成稿表达过似：换开头方式与组织结构重写，"
                        "事实与取材不变（基准已附在题目上方，先读再写）"
                    ],
                )
                return _GateOutcome(rejected=True, rejected_by="diversity")
    position = _position_gate(attempts, overs, semantic_left=semantic_left, by_number=by_number)
    if position is not None:
        return position
    # 复述闸（听懂了没，比评分狠）：无上下文观众闭卷复述 + 感受流缺口分类处置。
    # 文字稿=钩子+正文+引导（观众听到的全文）——钩子直接影响「主角目标明确」判定
    if retell_on:
        try:
            retell_report = retell_check(
                "\n".join(
                    part
                    for part in (
                        script.hook,
                        *(seg.text for seg in script.segments),
                        script.cta,
                    )
                    if part.strip()
                ),
                llm,
            )
        except Exception:  # noqa: BLE001 - 复述是增益不是依赖：失败安静跳过
            retell_report = None
        if retell_report is not None:
            attempts[-1]["retell"] = retell_report.to_json()
            if not retell_report.passed and semantic_left:
                items = [
                    "- 重写目标：让没看过的人能说清谁、要什么、钱/物从谁到谁、"
                    "此刻还悬着什么；再删冗余、拆长句"
                ]
                if not retell_report.answer("goal") and retell_report.goal_gap:
                    items.append(
                        f"- 主角目标缺口原句：「{retell_report.goal_gap}」"
                        "——这句没交代他要什么"
                    )
                if not retell_report.answer("unresolved") and retell_report.suspense_gap:
                    items.append(
                        f"- 结尾缺口原句：「{retell_report.suspense_gap}」"
                        "——这句没交代他此刻的处境"
                    )
                items.extend(
                    f"- 「{c['quote']}」："
                    f"{_RETELL_FIX_BY_ISSUE.get(c['issue'], _RETELL_FIX_BY_ISSUE['unclear'])}"
                    for c in retell_report.confusions[:4]
                )
                blind = str(retell_report.retell or "").strip()
                if blind and blind != "没记住":
                    items.append(f"- 观众闭卷复述（错位处以此为准）：{blind[:400]}")
                attempts[-1]["rejected_by"] = "retell"
                _add_feedback(attempts, items)
                return _GateOutcome(rejected=True, rejected_by="retell")
    # 六维语义评审（软批注）：≥8 干净 / 7~8 批注 / <7 拒稿走语义预算
    if judge_on and settings is not None:
        verdict = variant_scoring.score_one(
            _script_as_plan_like(script),
            "整篇解说线",
            settings,
            trace_dir=trace_path.parent if trace_path is not None else None,
        )
        if verdict is not None:
            total = float(verdict.get("total") or 0.0)
            hook_power = _hook_power_of(verdict)
            suggestion = str(verdict.get("suggestion") or "").strip()
            judge_trace: dict[str, Any] = {
                "total": total,
                "suggestion": suggestion,
                "tier": (
                    "clean"
                    if total >= _JUDGE_NOTE_BELOW
                    else ("note" if total >= _JUDGE_REJECT_BELOW else "reject")
                ),
            }
            if hook_power is not None:
                judge_trace["hook_power"] = hook_power
            attempts[-1]["judge"] = judge_trace
            hook_low = hook_power is not None and hook_power < _HOOK_POWER_MIN
            hook_retried = any(
                isinstance(i.get("judge"), dict)
                and isinstance(i["judge"].get("hook_power"), (int, float))
                and not isinstance(i["judge"].get("hook_power"), bool)
                and float(i["judge"]["hook_power"]) < _HOOK_POWER_MIN
                for i in attempts[:-1]
            )
            feedback = [f"- 评审建议：{suggestion}"] if suggestion else []
            if hook_low:
                feedback.append(
                    f"- 开头钩子力 {hook_power:g}/10 未到 {_HOOK_POWER_MIN:g}："
                    "只重写开场钩子（hook），第一句必须同时给出具体人物+处境/赌注+"
                    "打破预期的悬念；正文事实、段序和 CTA 保持不动"
                )
            if total < _JUDGE_REJECT_BELOW and semantic_left:
                attempts[-1]["rejected_by"] = "judge"
                _add_feedback(attempts, feedback)
                return _GateOutcome(rejected=True, rejected_by="judge")
            if hook_low and not hook_retried and semantic_left:
                attempts[-1]["rejected_by"] = "hook"
                _add_feedback(attempts, feedback)
                return _GateOutcome(rejected=True, rejected_by="hook")
    return _GateOutcome(rejected=False, rejected_by="")


def _candidates_of(
    episode_inputs: list[dict[str, Any]], settings: dict[str, str]
) -> list[Candidate]:
    """按设置算候选表：`narration.flow_candidates`（默认 1）关掉就回旧链路。

    留这个开关不是为了长期并存，而是为了真机出一条差片时能立刻分清「是候选表
    不灵还是别处不灵」——回滚一层，比对着两条链路猜快得多。
    """
    if str(settings.get("narration.flow_candidates", "1")).strip() != "1":
        return []
    score = min_score_from_settings(settings)
    try:
        return candidates_from_inputs(episode_inputs, min_score=score)
    except (KeyError, TypeError, ValueError):
        logger.warning("候选表算不出来，本轮回落引文对齐", exc_info=True)
        return []


def _record_layout_notes(
    attempts: list[dict[str, Any]],
    *,
    deduped: int,
    clamped: int,
    invalid_nos: list[int],
    candidates: list[Candidate] | None,
) -> None:
    """落位侧三笔账：同锚去重、强拍裁剪、段号用不上（都记账，后者进反馈）。

    号写错不是「差不多能过」：不退回重写，这句会静默变成无锚续写，落到它不该
    落的位置（旧链路最难查的一类漂移）——所以既记账也写反馈。
    """
    if deduped:
        attempts[-1]["anchor_deduped"] = deduped
    if clamped:
        attempts[-1]["highlights_clamped"] = clamped
    if invalid_nos:
        bad = "、".join(str(no) for no in dict.fromkeys(invalid_nos))
        upper = candidates[-1].number if candidates else 0
        attempts[-1]["candidate_no_invalid"] = invalid_nos
        _add_feedback(
            attempts,
            [
                f"- 段号 {bad} 用不上（不在 1–{upper} 的选段表里，或位置已经过去了）："
                f"改成表里靠后的号，或整句并入相邻段的解说"
            ],
        )


def write_flow_script(
    llm: LlmClient,
    episode_inputs: list[dict[str, Any]],
    *,
    project_name: str,
    angle_block: str,
    style_directives: str = "",
    genre: str = "",
    trace_path: Path | None = None,
    prompts: dict[str, str] | None = None,
    prior_texts: list[str] | None = None,
    settings: dict[str, str] | None = None,
    past_copies: list[str] | None = None,
    candidates: list[Candidate] | None = None,
) -> Script:
    """整篇线主入口：**先排片（候选表）→ 按号写稿** → 闸链（audit 硬闸 → 跨片避重 →
    预算 → 复述 → 六维评审批注）→ 交付。

    S4 起写稿顺序倒过来了：候选表由素材算好先行（`narration.candidates`），模型只
    选号写字；候选表为空（素材没算过冲突分）时自动回落到旧的引文对齐链路——两条
    路都能走，但只有按号那条能保证「窗口是真实起止」。

    闸链语义（W8/W9）：audit hard 独立不限次内重掷；跨片避重/预算/复述/评审
    四类**语义拒稿共享预算** `_MAX_SEMANTIC_REJECTS`；最后一轮无论各闸结论如何
    都采纳带批注（评审低分/复述缺卡不该把活儿拦死——软信号红线）。评审与复述
    失败都安静跳过（质检是增益不是依赖）。``settings`` 缺省 None（测试/直调）：
    语义闸全关，行为与 W6 一致。
    """
    if candidates is None and settings is not None:
        candidates = _candidates_of(episode_inputs, settings)
    system, user_prompt = build_flow_request(
        episode_inputs,
        project_name=project_name,
        angle_block=angle_block,
        style_directives=style_directives,
        genre=genre,
        prompts=prompts,
        past_copies=past_copies,
        candidates=candidates,
    )
    transcript = [
        {
            "episode": int(ep["number"]),
            "start": float(seg["start"]),
            "end": float(seg["end"]),
            "text": str(seg.get("text") or ""),
        }
        for ep in episode_inputs
        for seg in ep.get("segments") or []
    ]
    durations = {
        int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs
    }
    retell_on = settings is not None and (
        str(settings.get("narration.flow_retell", "1")).strip() == "1"
    )
    judge_on = settings is not None and (
        str(settings.get("narration.flow_judge", "1")).strip() == "1"
    )
    attempts: list[dict[str, Any]] = []
    script: Script | None = None
    semantic_rejections = 0
    for attempt in range(_MAX_ATTEMPTS):
        feedback: list[str] = [
            str(item)
            for item in (attempts[-1].get("rewrite_feedback") if attempts else None) or []
        ]
        ask = (
            user_prompt + "\n\n上一稿按这些意见重写（逐条落实）：\n" + "\n".join(feedback)
            if feedback
            else user_prompt
        )
        raw: Any = None
        clamped = 0
        deduped = 0
        overs: list[dict[str, Any]] = []
        invalid_nos: list[int] = []
        try:
            set_prompt_key("prompt.flow_system")
            raw = llm.chat_json(system, ask, temperature=0.75)
            script, overs, deduped, clamped, invalid_nos = _parse_and_layout(
                raw, episode_inputs, candidates
            )
        except (LlmUnavailable, ValidationError, ValueError, TypeError, KeyError) as exc:
            format_like = _is_format_failure(exc)
            attempt_trace: dict[str, Any] = {
                "error": f"{type(exc).__name__}: {exc}",
                "error_kind": "format" if format_like else "service",
            }
            if raw is not None:
                attempt_trace["raw"] = raw
            if format_like:
                # 解析/字段错误转成下一轮纠错反馈：循环开头会读
                # attempts[-1].rewrite_feedback 拼进 ask，避免同温空转。
                attempt_trace["rewrite_feedback"] = _format_failure_feedback(exc)
            attempts.append(attempt_trace)
            if (
                not format_like
                and isinstance(exc, LlmUnavailable)
                and attempt < _MAX_ATTEMPTS - 1
            ):
                delay = _RETRY_BACKOFF_S[min(attempt, len(_RETRY_BACKOFF_S) - 1)]
                logger.warning(
                    "LLM 服务类失败，%.0fs 后重试 (%d/%d)", delay, attempt + 1, _MAX_ATTEMPTS
                )
                time.sleep(delay)
            elif format_like:
                logger.info(
                    "整篇线第 %d 轮结构化输出失败（%s），带纠错反馈立即重问",
                    attempt + 1,
                    type(exc).__name__,
                )
            continue
        last_attempt = attempt == _MAX_ATTEMPTS - 1
        if len(script.segments) < _MIN_BODY_LINES:
            kept = len(script.segments)
            attempts.append(
                {
                    "raw": raw,
                    "accepted": False,
                    "segments_kept": kept,
                    "rejected": f"正文仅 {kept} 句（要求至少 {_MIN_BODY_LINES} 句）",
                }
            )
            script = None
            continue
        attempts.append({"raw": raw, "parsed": True, "segments_kept": len(script.segments)})
        _record_layout_notes(
            attempts,
            deduped=deduped,
            clamped=clamped,
            invalid_nos=invalid_nos,
            candidates=candidates,
        )
        semantic_left = (
            semantic_rejections < _MAX_SEMANTIC_REJECTS
            and attempt < _MAX_ATTEMPTS - 1
        )
        hard_fails, soft_fails = _audit_hard(
            attempts, script, transcript, durations, prior_texts, by_number=bool(candidates)
        )
        if hard_fails and not last_attempt:
            script = None
            continue
        if hard_fails:
            # T0-1：末轮带批注接受。audit 明细/反馈已由 _audit_hard 写入本 attempt，
            # 终稿回到 script_driver 会再跑一次 audit_script 落 plan.defects。
            attempts[-1].setdefault("accepted_with_notes", []).extend(
                f.rule_id for f in hard_fails
            )
        if semantic_left:
            _add_feedback(attempts, _soft_notes(soft_fails, script, candidates))
        gate = _run_semantic_gates(
            attempts,
            script,
            overs,
            past_copies=past_copies,
            retell_on=retell_on,
            judge_on=judge_on,
            settings=settings,
            trace_path=trace_path,
            llm=llm,
            semantic_left=semantic_left,
            by_number=bool(candidates),
        )
        if gate.rejected:
            semantic_rejections += 1
            script = None
            continue
        # accepted 只在**全链通过后**写：旧实现解析成功就写 True，之后才跑 audit 与
        # 语义闸，trace 里出现 `accepted: True` + `rejected_by: budget` 并存，失败信息
        # 还会把这个 True 一起打出来——读 trace 的人得先反着理解一遍。
        attempts[-1]["accepted"] = True
        dump_trace(trace_path, {"attempts": attempts, "script": script.model_dump()})
        return script
    tail = attempts[-1] if attempts else {}
    raise ValueError(_terminal_flow_error(tail))


def _line_fields(raw: Any) -> FlowLine:
    """一行 JSON → FlowLine（quote/text/highlight/no/emo；highlight 只在正文行有意义）。"""
    if not isinstance(raw, dict):
        raise ValueError("锚定句不是 JSON 对象")
    return FlowLine(
        quote=str(raw.get("quote") or ""),
        text=str(raw.get("text") or ""),
        highlight=bool(raw.get("highlight")),
        no=_optional_int(raw.get("no")),
        emo=normalize_emotion(raw.get("emo")),
    )


def _optional_int(raw: Any) -> int | None:
    """候选号宽容解析：数字、数字串都认；空/非法返回 None（当没给号）。"""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip().lstrip("#").strip()
    return int(text) if text.isdigit() else None


def _hook_line(raw: Any) -> HookLine:
    """钩子行：正文行字段 + 可选备选候选（多候选挑优）。"""
    line = _line_fields(raw)
    alt_raw = raw.get("alt") if isinstance(raw, dict) else None
    alt = _line_fields(alt_raw) if isinstance(alt_raw, dict) else None
    return HookLine(quote=line.quote, text=line.text, alt=alt)
