"""有效增量自检（判官 + 确定性校验 + 指标 + 问题单）。

把「听懂之后有没有原剧之外的独立表达」做成可计算、可留痕的报告：
- 判官逐句摘录解说原句并标 label / basis；代码负责引文接地、外部依据校验、
  指标计算与问题单，不让 LLM 给总分或判最终结论；
- 默认 advisory：报告落库并给重写建议，不单独拒稿；strict 由用户手动开启，
  未达门槛落 fail（配合质量门 Q3 进入 needs_review）；
- 外部事实只允许引用 background_pack 中可引用授权的条目；
- 可懂优先：retell 失败或未测时总评不得判 ok。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from pydantic import BaseModel

from dramaclip.engines.llm_trace import set_prompt_key
from dramaclip.engines.narration import background_pack, mode_vocab
from dramaclip.engines.semantic.llm_client import LlmClient
from dramaclip.engines.semantic.llm_client import client_for as client_for

PROMPT_KEY = "prompt.increment_system"
PROMPT_VERSION = "increment-v1"
LEVEL_OFF = "off"
LEVEL_ADVISORY = "advisory"
LEVEL_STRICT = "strict"
LEVELS = (LEVEL_OFF, LEVEL_ADVISORY, LEVEL_STRICT)

LABELS = frozenset(
    {
        "plot_retell",
        "source_quote",
        "analysis",
        "thesis",
        "context",
        "comparison",
        "real_world",
        "reframe",
        "transition",
    }
)
INCREMENT_LABELS = frozenset(
    {"analysis", "thesis", "context", "comparison", "real_world", "reframe"}
)
EXTERNAL_LABELS = frozenset({"context", "comparison", "real_world"})
NON_INCREMENT_LABELS = frozenset({"plot_retell", "source_quote", "transition"})

MIN_RATIO = 0.15
MIN_VIEWPOINT = 3
VIEWPOINT_MAX = 5
MIN_UNITS_SHORT = 1
MIN_UNITS_LONG = 2
LONG_FORM_S = 60.0

_PUNCT = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")


def _norm(text: str) -> str:
    return _PUNCT.sub("", str(text or ""))


class AngleIncrement(BaseModel):
    """角度的增量锚点：主观点 + 类型 + 依据（可选字段，旧冻结 JSON 无此键）。"""

    type: str = ""
    thesis: str = ""
    basis: str = ""


@dataclass
class IncrementReport:
    level: str = LEVEL_ADVISORY
    status: str = "untested"
    thesis: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    units: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, str]] = field(default_factory=list)
    blind_spots: list[str] = field(default_factory=list)
    rewrite_hints: list[str] = field(default_factory=list)
    prompt_version: str = PROMPT_VERSION

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


_SYSTEM_PROMPT = """你是一位挑剔的内容审查员，也是关掉画面只听解说的普通观众。
下面给你一段短剧解说稿（【解说旁白】）、可选的原始台词上下文（【原剧台词】），
以及可选的【背景资料包】。你的任务：逐句判断这段解说有没有原剧之外的「有效增量」。

判定单元：按语义单元逐句摘录【解说旁白】原句，每句只给一个主标签：
- plot_retell：把原剧已发生事件、人物关系、台词大意换词复述，没有新增判断或信息（不算增量）
- source_quote：直接引用原台词/原声爆点（不算增量）
- analysis：基于原剧事实的因果、动机、叙事机制分析（算增量）
- thesis：明确立场、价值判断、主题表达（算增量）
- context：行业、职业、制度、常识等背景知识（算增量，必须引用背景资料 id）
- comparison：与同类题材、角色、作品或常见套路的对比（算增量，具体对比对象须来自背景资料 id）
- real_world：现实案例、社会话题、观众处境延伸（算增量，具体案例/数据须来自背景资料 id）
- reframe：视角或结构重组带来新意义（算增量，需写清新增意义）
- transition：过场、衔接、纯情绪感叹（不算增量）

硬规则：
1. 只奖励原剧之外的信息、分析、观点、对比、现实延伸、有效重构；同义词替换、倒序复述、
   把原台词改成转述、只加「太炸裂了/太解气了」类情绪词，一律标 plot_retell 或 transition。
2. quote 必须逐字摘录【解说旁白】原句，不许改写、概括或编造。
3. 外部事实（context / comparison / real_world）的 basis 必须是
   {"type":"pack","ref":"资料id"}，且 id 必须来自【背景资料包】；没有对应资料就降级为
   thesis 或 analysis，禁止编造数据、法条、案例、剧名或来源。
4. 观点要与剧情证据相连，不要因为观点尖锐就加分；不要把观点写成事实。
5. 每句都要给 basis：source（依据原剧事实/台词；ref 可留空，若填只填一小段逐字原台词，
   不要写「原剧台词」「原剧事件」这类描述）| pack（资料 id）| opinion | none。

只输出 JSON（不要多余文字）：
{
  "thesis": "一句话总结本片观点；通篇没有观点就写空串",
  "viewpoint_clarity": 1到5的整数,
  "units": [
    {
      "quote": "逐字摘录的解说原句",
      "label": "说明中的九个标签之一",
      "basis": {"type": "source|pack|opinion|none", "ref": "原剧事实/资料id/留空"},
      "note": "为什么这样标（不超过 40 字）"
    }
  ],
  "blind_spots": ["证据不足或无法确认的疑点，没有就给空数组"]
}
viewpoint_clarity 含义：5=能一句话准确说出立场且回扣剧情；4=有明确观点但需结合剧情细节；
3=有态度但停在情绪或泛泛评价；2=只有零散评论；1=通篇没有观点。
units 要覆盖本片的主要解说句；没有可标单元就给空数组。"""

_WRITE_GUIDE = (
    "\n【有效增量写法】增量句必须按「剧情触发 → 增量一句 → 回扣剧情/悬念」自然嵌入，"
    "不要写成论文式段落或「剧情 + 硬插一段评论」；外部事实只能引用【背景资料包】中给出的"
    "资料 id，没有资料就只写基于剧情的分析或观点，禁止编造数据、法条、案例、剧名；"
    "不要为了凑增量牺牲钩子、主线可懂度与防剧透。"
)


def level_of(settings: dict[str, str] | None) -> str:
    """读取增量档位；缺键按 off（老配置/测试桩不偷跑 LLM），配置默认值由 config 注入。"""
    raw = str((settings or {}).get("narration.increment_level") or "").strip().lower()
    return raw if raw in LEVELS else LEVEL_OFF


def _pack_items(settings: dict[str, str] | None) -> list[dict[str, str]]:
    return background_pack.parse_pack((settings or {}).get(background_pack.SETTINGS_KEY))


def angle_guide(settings: dict[str, str] | None) -> str:
    """角度选题的增量引导块（只打开增量档位且非零文案模式时注入）。"""
    level = level_of(settings)
    if level == LEVEL_OFF:
        return ""
    items = _pack_items(settings)
    usable = sorted(background_pack.citable_ids(items))
    if usable:
        types = "analysis / thesis / context / comparison / real_world / reframe"
        basis_rule = (
            "context/comparison/real_world 的 basis 只能引用背景资料 id"
            f"（可用：{'、'.join(usable)}）；其余可写 source/opinion 或留空"
        )
    else:
        types = (
            "analysis / thesis / reframe"
            "（没有背景资料包，禁止 context/comparison/real_world）"
        )
        basis_rule = "basis 只能指向原剧事实（source）或留空/opinion；禁止编造外部事实"
    pack_text = background_pack.pack_block(items, limit=4) if items else ""
    return (
        ("\n" + pack_text if pack_text else "")
        + "\n【增量锚点】每条角度除既有字段外另加 increment 对象："
        '{"type": "增量类型", "thesis": "一句话主观点", '
        '"basis": "source:原剧事实 或 pack:资料id 或留空"}。'
        f"增量类型可选 {types}；主观点必须回扣本剧剧情；{basis_rule}；zero_copy 模式不需要。"
    )


def writing_context(settings: dict[str, str] | None, query: str = "") -> str:
    """写稿提示词附带的背景资料包 + 增量写法块；关档或没有内容时返回空串。"""
    level = level_of(settings)
    if level == LEVEL_OFF:
        return ""
    items = _pack_items(settings)
    pack_text = background_pack.pack_block(items, query=query)
    if not items:
        pack_text = (
            "【背景资料包】未提供：只写基于剧情的分析或观点，"
            "禁止编造外部数据、法条、案例与来源。"
        )
    return "\n" + pack_text + _WRITE_GUIDE


def untested_report(level: str, reason: str = "") -> IncrementReport:
    detail = f"有效增量自检未运行{('：' + reason) if reason else ''}"
    return IncrementReport(
        level=level if level in LEVELS else LEVEL_ADVISORY,
        status="untested",
        metrics={
            "duration_s": 0.0,
            "increment_units": 0,
            "increment_ratio": 0.0,
            "pure_retell_ratio": 0.0,
            "viewpoint_clarity": 0,
            "thesis_count": 0,
            "type_coverage": 0,
            "ungrounded_external_claims": 0,
            "off_screen_retell": {"passed": None, "reasons": []},
        },
        issues=[
            {
                "location": "全篇",
                "evidence": "",
                "impact": detail,
                "fix": "检查 LLM 配置后重掷方案，或人工确认后继续",
                "rule": "increment.untested",
                "protect": "",
            }
        ],
    )


def _clamp_clarity(raw: Any) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 1
    return max(1, min(VIEWPOINT_MAX, value))


def _issue(
    rule: str,
    *,
    location: str,
    evidence: str,
    impact: str,
    fix: str,
    protect: str = "保留本段已有的钩子、金句与剧情事实",
) -> dict[str, str]:
    return {
        "location": location,
        "evidence": evidence[:160],
        "impact": impact,
        "fix": fix,
        "rule": rule,
        "protect": protect,
    }


def _parse_units(
    raw_units: Any,
    narration_norm: str,
    *,
    usable_pack_ids: set[str],
    all_pack_ids: set[str],
    source_norm: str,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, str]], int]:
    units: list[dict[str, Any]] = []
    blind: list[str] = []
    ungrounded: list[dict[str, str]] = []
    for raw in raw_units if isinstance(raw_units, Sequence) else []:
        if not isinstance(raw, dict):
            continue
        quote = str(raw.get("quote") or "").strip()[:160]
        if not quote or _norm(quote) not in narration_norm:
            if quote:
                blind.append(f"引文不在解说正文：{quote[:40]}")
            continue
        label = str(raw.get("label") or "").strip()
        if label not in LABELS:
            blind.append(f"标签非法（{label[:20] or '空'}）：{quote[:30]}")
            continue
        raw_basis = raw.get("basis")
        basis = raw_basis if isinstance(raw_basis, dict) else {}
        btype = str(basis.get("type") or "").strip() or (
            "opinion" if label not in EXTERNAL_LABELS else "none"
        )
        ref = str(basis.get("ref") or "").strip()[:80]
        valid_basis = True
        reason = ""
        if label in EXTERNAL_LABELS:
            if btype != "pack" or not ref:
                valid_basis, reason = False, "外部事实缺少背景资料依据"
            elif ref in usable_pack_ids:
                valid_basis = True
            elif ref in all_pack_ids:
                valid_basis, reason = False, f"资料 {ref} 为 study_reference，不可作为事实引用"
            else:
                valid_basis, reason = False, f"资料 id 不在背景资料包：{ref}"
        elif btype == "pack" and ref and ref not in all_pack_ids:
            valid_basis, reason = False, f"资料 id 不在背景资料包：{ref}"
        # source 只是原剧出处标签：判官常把 ref 写成「原剧台词」这类概述而非逐字原句，
        # 不能因此把 analysis/thesis 判成无增量（校准实锤：整篇分析句全被
        # 这个检查清成 0 增量）。只有外部事实的 pack id 才做确定性校验。
        increment = label in INCREMENT_LABELS and valid_basis
        entry = {
            "quote": quote,
            "label": label,
            "increment": increment,
            "basis": {"type": btype, "ref": ref},
            "note": str(raw.get("note") or "").strip()[:80],
        }
        if not valid_basis:
            entry["ungrounded"] = True
            blind.append(f"{reason}：{quote[:30]}")
        if label in EXTERNAL_LABELS and not valid_basis:
            ungrounded.append({"quote": quote, "reason": reason or "外部事实无依据"})
        units.append(entry)
    return units, blind, ungrounded, len(ungrounded)


def _report_status(
    *,
    retell_passed: bool | None,
    level: str,
    bridge_scope: bool,
    density_below: bool,
    grounding_below: bool,
) -> str:
    if retell_passed is None:
        return "untested"
    if level == LEVEL_STRICT:
        return "fail" if grounding_below or density_below else "ok"
    # 原声主导模式的密度问题只留在 issues 供诊断，不把总评打成 warn。
    return "warn" if grounding_below or (density_below and not bridge_scope) else "ok"


def increment_check(
    narration: str,
    client: LlmClient,
    *,
    background_pack_items: list[dict[str, str]] | None = None,
    source_context: str = "",
    retell_passed: bool | None = None,
    duration_s: float = 0.0,
    level: str = LEVEL_ADVISORY,
    mode: str = "",
) -> IncrementReport:
    """调判官 + 确定性校验，产出报告；LLM 输出畸形按 ValueError 抛出由调用方降级。"""
    items = list(background_pack_items or [])
    pack_text = background_pack.pack_block(items) if items else "【背景资料包】未提供"
    user = f"【解说旁白】\n{narration.strip()}\n\n{pack_text}"
    if source_context.strip():
        user += f"\n\n【原剧台词（依据核对用）】\n{source_context.strip()[:6000]}"
    set_prompt_key(PROMPT_KEY)
    answer = client.chat_json(_SYSTEM_PROMPT, user, temperature=0.2)
    if not isinstance(answer, dict):
        raise ValueError("有效增量判官输出不是 JSON 对象")
    narration_norm = _norm(narration)
    source_norm = _norm(source_context)
    units, blind, ungrounded, ungrounded_count = _parse_units(
        answer.get("units"),
        narration_norm,
        usable_pack_ids=background_pack.citable_ids(items),
        all_pack_ids=background_pack.all_ids(items),
        source_norm=source_norm,
    )
    metrics_duration = (
        float(duration_s) if duration_s > 0 else max(1.0, len(narration.strip()) / 3.4)
    )
    total = len(units)
    increment_units = sum(1 for unit in units if unit["increment"])
    ratio = round(increment_units / total, 3) if total else 0.0
    pure_retell = sum(1 for unit in units if unit["label"] == "plot_retell")
    pure_ratio = round(pure_retell / total, 3) if total else 0.0
    clarity = _clamp_clarity(answer.get("viewpoint_clarity"))
    thesis = str(answer.get("thesis") or "").strip()[:120]
    thesis_count = sum(1 for unit in units if unit["label"] == "thesis")
    if thesis and thesis_count == 0:
        thesis_count = 1
    coverage = len({unit["label"] for unit in units if unit["increment"]})
    min_units = MIN_UNITS_SHORT if metrics_duration <= LONG_FORM_S else MIN_UNITS_LONG
    bridge_scope = mode in mode_vocab.ORIGINAL_LED_BRIDGE_MODES
    density_enforced = level == LEVEL_STRICT or not bridge_scope
    issues: list[dict[str, str]] = []
    if retell_passed is False:
        issues.append(
            _issue(
                "increment.retell_failed",
                location="全篇",
                evidence="",
                impact="复述测试未通过：观众没听懂，增量再多也不能判通过",
                fix="先按复述卡点改到能听懂，再补增量句",
            )
        )
    elif retell_passed is None:
        issues.append(
            _issue(
                "increment.retell_untested",
                location="全篇",
                evidence="",
                impact="复述测试未运行：可懂度未测，总评不能判通过",
                fix="开启复述测试后重掷，或人工确认后继续",
            )
        )
    if increment_units < min_units:
        issues.append(
            _issue(
                "increment.low_units",
                location="全篇",
                evidence=f"有效增量句 {increment_units} 句（需要至少 {min_units} 句）",
                impact="几乎全是原剧复述，没有原剧之外的信息、分析或观点",
                fix="选一处剧情转折，补一句基于剧情的分析或主观点（触发→增量→回扣）",
            )
        )
    if ratio < MIN_RATIO:
        issues.append(
            _issue(
                "increment.low_ratio",
                location="全篇",
                evidence=f"增量占比 {ratio:.0%}（门槛 {MIN_RATIO:.0%}）",
                impact="增量句太少，整体仍接近换词复述",
                fix="把连续复述段落合并压缩，腾出一句增量分析或观点",
            )
        )
    if not thesis:
        issues.append(
            _issue(
                "increment.no_thesis",
                location="全篇",
                evidence="",
                impact="通篇没有可复述的主观点",
                fix="先定一句话主观点，再回扣剧中人物或事件",
            )
        )
    if clarity < MIN_VIEWPOINT:
        issues.append(
            _issue(
                "increment.low_viewpoint",
                location="全篇",
                evidence=f"观点清晰度 {clarity}/{VIEWPOINT_MAX}",
                impact="观点停在情绪或泛泛评价，不能形成可复述的判断",
                fix="把泛泛评价改成有立场的判断句，并回扣具体剧情证据",
            )
        )
    for record in ungrounded:
        issues.append(
            _issue(
                "increment.ungrounded_external",
                location="解说原句",
                evidence=record["quote"],
                impact=f"外部事实无有效依据（{record['reason']}）",
                fix="改成基于剧情的分析/观点，或引用背景资料包中可引用的资料 id",
            )
        )
    streak_start: int | None = None
    for index, unit in enumerate(units + [{"label": ""}]):
        if unit["label"] == "plot_retell":
            if streak_start is None:
                streak_start = index
        elif streak_start is not None:
            if index - streak_start >= 3:
                quotes = " / ".join(
                    str(item["quote"])[:30] for item in units[streak_start:index]
                )
                issues.append(
                    _issue(
                        "increment.pure_retell_streak",
                        location=f"units[{streak_start}+]",
                        evidence=quotes,
                        impact="连续 3 个单元都在复述剧情，观众容易划走",
                        fix="在触发与回扣之间插一句判断或背景分析",
                    )
                )
            streak_start = None
    rewrite_hints = list(dict.fromkeys(issue["fix"] for issue in issues if issue["fix"]))
    density_below = increment_units < min_units or ratio < MIN_RATIO or clarity < MIN_VIEWPOINT
    status = _report_status(
        retell_passed=retell_passed,
        level=level,
        bridge_scope=bridge_scope,
        density_below=density_below,
        grounding_below=retell_passed is False or ungrounded_count > 0,
    )
    blind.extend(str(item).strip() for item in answer.get("blind_spots") or [] if str(item).strip())
    return IncrementReport(
        level=level if level in LEVELS else LEVEL_ADVISORY,
        status=status,
        thesis=thesis,
        metrics={
            "duration_s": round(metrics_duration, 1),
            "evaluation_scope": "original_led_bridge" if bridge_scope else "narration_commentary",
            "density_gate": "enforced" if density_enforced else "diagnostic",
            "increment_units": increment_units,
            "increment_ratio": ratio,
            "pure_retell_ratio": pure_ratio,
            "viewpoint_clarity": clarity,
            "thesis_count": thesis_count,
            "type_coverage": coverage,
            "ungrounded_external_claims": ungrounded_count,
            "off_screen_retell": {"passed": retell_passed, "reasons": []},
        },
        units=units,
        issues=issues,
        blind_spots=list(dict.fromkeys(blind)),
        rewrite_hints=rewrite_hints,
    )
