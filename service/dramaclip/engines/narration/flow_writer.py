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

import difflib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from dramaclip.engines.genre_taxonomy import genre_emphasis_block
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key
from dramaclip.engines.narration import audit as narration_audit
from dramaclip.engines.narration import diversity, variant_scoring
from dramaclip.engines.narration.candidates import (
    Candidate,
    candidates_from_inputs,
    min_score_from_settings,
)
from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS
from dramaclip.engines.narration.retell import retell_check
from dramaclip.engines.narration.scriptwriter import (
    FUNDAMENTALS,
    Script,
    ScriptSegment,
    estimate_duration,
    format_mute_canvas,
    format_transcript_episodes,
    format_visual_tracks,
)
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.semantic.llm_client import LlmClient, LlmUnavailable
from dramaclip.engines.tts.emotion import normalize_emotion

logger = logging.getLogger(__name__)

SCRIPT_LLM_TIMEOUT_S = 600.0
_MAX_ATTEMPTS = 3
_RETRY_BACKOFF_S = (15.0, 30.0)
_FUZZY_ANCHOR_RATIO = 0.55
_MIN_BODY_LINES = 4  # 正文句数下限（防退化，同剧本链段数下限纪律）
_BUDGET_TOL_S = 0.5  # 锚窗预算判定容差：小超不退稿（渲染期收短兜底够用）
_HOOK_MIN_CHARS = 6  # 首选钩子低于此字数视为无效，备选候选接管
_JUDGE_REJECT_BELOW = 7.0  # 六维评审总分低于此值触发重掷；7.0~8.0 只记批注不拒
_JUDGE_NOTE_BELOW = 8.0  # 批注线：≥8.0 干净采纳
_MAX_SEMANTIC_REJECTS = 2  # 语义类拒稿（预算/复述/评审）共享预算；audit 硬闸独立
_MAX_HIGHLIGHTS = 4  # 强拍标注确定性上限：全标 true 就退化成「拍拍都停」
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


def _flow_system() -> str:
    return (
        "【身份与边界】\n"
        "你是这部剧的解说编剧。你看到的只有下面给出的台词转写节选（可能是每集跨头尾的抽样，不是全集逐字）；集外的故事一概不知，也不要补。"
        "你要交付的是导看全集的推广片：讲完，观众要连夜去刷原剧。\n"
        "【任务】\n"
        "本轮交付形态：**一篇连贯的解说文章**，不是时间轴——不需要你算任何时间戳、"
        "不需要管画面窗口，画面落点由后置工序按你的台词引用自动对齐。只管把故事"
        "讲得抓人。\n"
        + FUNDAMENTALS
        + "\n【CTA】" + RULE_TEXTS["cta_three_part"] + "\n"
        + "\n【开场：四种形态里挑最贴这部题材的一种】\n"
        "无论选哪种，第一句都必须落在具体事实或具体处境上（身份/生死/数字/当众打脸），"
        "禁「他竟然…」式空钩。\n"
        "①结局前置：第一句就抛最震撼的结果或瞬间，不做任何铺垫（复仇/犯罪/反转题材顺手）；\n"
        "②反常识断言：一句颠覆常识的判断或反问，逼观众想反驳（人性/现实题材顺手）；\n"
        "③绝境点名：把窒息级的困境和具体处境叠进一句（灾难/求生/家庭题材顺手）；\n"
        "④诡异疑问：呈现一个说不通的场景，让人必须问为什么（悬疑/奇幻题材顺手）。\n"
        "首句控制在口播三秒念得完的长度。\n"
        "【输出】\n"
        "只输出 JSON，不要多余文字："
        '{"hook": {"quote": "开场句依据的原文台词，一字不差摘录，无则空串", '
        '"text": "开场钩子句", "alt": {"quote": "…", "text": "备选钩子，换一个切角；'
        "没有把握就省略\"}, "
        '"segments": [{"quote": "该句依据的原文台词，无则空串", "text": "解说句", '
        '"highlight": true 可选, "emo": "语气档，可选" }…], '
        '"cta": {"quote": "…", "text": "结尾引导句"}}。\n'
        "【引用纪律】\n"
        "每个句子的 quote 从下方转写台词行里**一字不差**摘录（可以是该句"
        "台词的开头片段），后置工序按它把这句对齐到画面窗口；多数句子应当有锚，"
        "纯转场/情绪句可给空串；**同一句台词最多被一个句子引用**——两处引用同一段"
        "画面就是紧挨着复读。text 是写给观众听的解说，不要照抄 quote 的台词原文"
        "——被引用的台词由画面原声呈现，你写的是承接与推进。\n"
        "【highlight 纪律】\n"
        "全文挑 2~4 个最强拍标 true（枪响/死亡/重大反转/"
        "开场炸点这一级的事件）——只有这些句的解说结束后画面会留一小段原声呼吸"
        "（旁白停、剧情声透出来收尾）；留白是标点不是空格，句句都停等于没停。\n"
        "【语气纪律】\n"
        "每句可以标一个语气档（可选，拿不准就不写）：urgent 紧迫 / angry 压着怒气 / "
        "sad 低沉悲伤 / afraid 发虚恐惧 / surprised 突然拔高 / suspense 压低留白 / "
        "calm 平实交代。\n"
        "**只标这句话本来就带的语气**：不许为了凑语气改事实、加词、换说法、拆句，"
        "也不许为了凑语气**删掉交代**（谁在做什么、谁对谁、为什么）——语气是标在已经"
        "写好的句子上的，不是改句子的理由。标了不加分，不标不扣分。同一档连用三句以上"
        "就换一档或留空——全片一个腔调，比没有腔调更糟。\n"
        "【交稿前自检】\n"
        "- 每句 quote 都能在转写里一字不差找到（或为空串）；\n"
        "- 同一句台词没有被两个句子引用；\n"
        "- 通读一遍：有没有一句是只为凑长度写的，删掉它。"
    )


#: 可编辑 UI 缺省：模块常量在导入期固定，登记表按名字取（见 llm_prompts.SPECS）。
FLOW_SYSTEM = _flow_system()


def build_flow_request(
    episode_inputs: list[dict[str, Any]],
    *,
    project_name: str,
    angle_block: str,
    style_directives: str = "",
    genre: str = "",
    prompts: dict[str, str] | None = None,
    past_copies: list[str] | None = None,
    candidates: list[Candidate] | None = None,
) -> tuple[str, str]:
    """纯函数：组装整篇线的 (system, user)，不调用 LLM（审计/回放工具复用）。

    `candidates` 非空时用户消息里多一张**选段表**，回读契约从「引文对齐」换成
    「按号选段」（S4）：模型只选号 + 写字，时间码一律由候选段的真实起止决定。
    """
    transcript_block = format_transcript_episodes(episode_inputs)
    if not transcript_block:
        raise ValueError("编剧无米下锅：所有集都没有台词转写")
    anchor_block = (
        "转写按集分组（每组以「【第N集】」单独一行开头），其后每行一条台词，"
        "格式为「开始-结束 台词」，时间为该集内的相对时间。"
        "受上下文预算限制，每组是该集跨头尾的均匀摘录（集首与集尾台词必定保留），"
        "不是全量逐字。你的 quote 必须从这些台词行里摘录。\n"
        "句子长度参考节奏：每句解说锚定的台词片段时长，按每秒约四个字的口播速度"
        "折算，就是它顺口的长度——关键冲突可以多给两句戏份，转场过渡一句带过即可；"
        "这是参考不是硬性上限，讲得自然优先。"
    )
    candidates_block = format_candidate_block(candidates or [])
    style_block = f"\n解说风格要求：{style_directives}" if style_directives != "" else ""
    visual_suffix = format_visual_tracks(episode_inputs)
    visual_suffix = f"\n\n{visual_suffix}" if visual_suffix else ""
    mute_block = format_mute_canvas(episode_inputs)
    mute_suffix = f"\n\n{mute_block}" if mute_block else ""
    user_prompt = (
        f"项目：{project_name}\n"
        f"句子数随剧情需要而定：把关键冲突讲透、反转给足戏份；故事短就少写几句。\n"
        f"{anchor_block}\n"
        f"{angle_block}\n"
        + (f"{candidates_block}\n" if candidates_block else "")
        + "台词转写：\n" + transcript_block
        + visual_suffix
        + mute_suffix
        + genre_emphasis_block(genre)
        + f"{style_block}"
    )
    override = (prompts or {}).get("prompt.flow_system")
    system = override if override else FLOW_SYSTEM
    avoid_block = diversity.past_copy_block(past_copies or [])
    if avoid_block:
        user_prompt = f"{avoid_block}\n{user_prompt}"
    return system, user_prompt


def format_candidate_block(candidates: list[Candidate]) -> str:
    """选段表（喂 LLM）：一行一段，号/集/起止/长度/冲突分/台词引子。

    为什么不给整篇时间轴：给时间码模型就会算时间码，而它算不准（旧链路「估算
    差半句」是同一件事的另一种表现）。给它一张**真实存在的段表**，它只需要做
    一件它擅长的事——决定讲哪几段、每段说什么。
    """
    if not candidates:
        return ""
    rows = [
        f"{item.number}. 第{item.episode_number}集 {item.start:.2f}-{item.end:.2f}s"
        f"（{item.duration_s:.1f}s，冲突 {item.score:.0f}）"
        + (f"「{item.quote}」" if item.quote else "（本段无台词，动作戏）")
        for item in candidates
    ]
    return (
        "【选段表·本轮按号选段】\n"
        "下面是编排层从素材里算出的**真实可铺段**，编号是唯一凭据。你只管选号、写字：\n"
        "不要算时间码，也不要再靠 quote 对齐画面。\n"
        + "\n".join(rows)
        + "\n填法：segments 每行写 {\"no\": 选段号, \"text\": \"解说句\", "
        "\"highlight\": true 可选}；纯转场/情绪句写 {\"no\": null, \"text\": …}。\n"
        "- no 必须来自上表，不许自己编号；号错了这句会被退回重写；\n"
        "- 一段最多用一次（同一段被两句引用＝紧挨着复读）；\n"
        "- **不必填满**：故事需要几句就用几段，宁可少而准，不要为凑长度硬塞；\n"
        "- 顺序跟着上表走（集号、时间递增），别跳来跳去。"
    )


def _transcript_index(
    episode_inputs: list[dict[str, Any]],
) -> list[tuple[int, float, float, str]]:
    return [
        (
            int(ep["number"]),
            float(seg["start"]),
            float(seg["end"]),
            str(seg.get("text") or "").strip(),
        )
        for ep in episode_inputs
        for seg in (ep.get("segments") or [])
        if str(seg.get("text") or "").strip()
    ]


def _next_episode(number: int, durations: dict[int, float]) -> int | None:
    """紧邻且有时长的下一集：缺时长的集铺不了轴，跳过。没有则 None。"""
    for ep in sorted(durations):
        if ep > number and durations[ep] > 0:
            return ep
    return None


def _anchor_of_quote(
    quote: str,
    transcripts: list[tuple[int, float, float, str]],
) -> tuple[int, float, float] | None:
    """quote → 依据的转写段 (集号, start, end)：精确子串优先，失配走 difflib 模糊。"""
    q = quote.strip()
    if not q:
        return None
    for number, start, end, text in transcripts:
        if q in text or text in q:
            return number, start, end
    best: tuple[float, int, float, float] | None = None
    for number, start, end, text in transcripts:
        ratio = difflib.SequenceMatcher(None, q, text).ratio()
        if ratio >= _FUZZY_ANCHOR_RATIO and (best is None or ratio > best[0]):
            best = (ratio, number, start, end)
    if best is None:
        return None
    _ratio, number, start, end = best
    return number, start, end


def _flow_to_script(
    flow: FlowScript,
    episode_inputs: list[dict[str, Any]],
    candidates: list[Candidate] | None = None,
) -> tuple[Script, list[dict[str, Any]], int, list[int]]:
    """铺轴：**优先按候选号落位**，没有号才回落到引文对齐（S4）。

    按号落位的意义不只是「少一层模糊匹配」：窗口用的是候选段**真实起止**，不再
    `end = start + 估算时长` 外推，所以「窗口 0.5s 装 37 字」这类段不会凭空出现——
    文案超窗会进 `overs` 退回模型收短，而不是悄悄把窗口拉长去够字数。

    返回 (script, 超预算明细, 同锚去重数, 无效段号列表)：
    - 同锚去重（W8）：同一段被第二个句子引用时，第二句降级为无锚续写——
      剪辑纪律「重复使用须写明意图」，模型没写意图时紧挨复读比跟随叙事更伤；
    - 无效段号（S4）：给了号但表里没有（编号/编错集），该句降级走引文，退回重写。
    """
    durations = {
        int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs
    }
    transcripts = _transcript_index(episode_inputs)
    by_no = {item.number: item for item in (candidates or [])}
    placed: list[ScriptSegment] = []
    cursor_by_ep: dict[int, float] = {}
    seen_anchors: set[tuple[int, float]] = set()
    used_nos: set[int] = set()
    deduped = 0
    invalid_nos: list[int] = []
    overs: list[dict[str, Any]] = []
    # 只铺 body 句：Script.hook/cta 是独立字段（build 链路专窗呈现 hook 首窗与
    # cta 尾窗），把 hook/cta 行也铺进 segments 会造成双份旁白+锚窗重叠。
    for line in flow.segments:
        text = line.text.strip()
        if not text:
            continue
        est = estimate_duration(text)
        span = None
        if line.no is not None:
            candidate = by_no.get(line.no)
            if candidate is None:
                invalid_nos.append(line.no)
            elif candidate.number in used_nos:
                deduped += 1  # 同段重用＝复读，降级为无锚续写
            else:
                used_nos.add(candidate.number)
                # 号是对的但位置已经过去了（模型偶发跳序）：不能倒回去压盖已铺的段，
                # 也不能把 end 留成小于 start 的零长度段（渲染期直接丢，文案凭空消失）。
                # 按无锚续写跟随光标，并记账退回重写。
                if candidate.start < cursor_by_ep.get(candidate.episode_number, 0.0):
                    invalid_nos.append(line.no)
                else:
                    span = (candidate.episode_number, candidate.start, candidate.end)
        if span is not None:
            number, start, end = span
            window = max(end - start, 0.0)
            if est > window + _BUDGET_TOL_S:
                # 文案比这段画面长：不拉窗，交给收短（S4 的「不必填满」另一半）
                overs.append(
                    {
                        "text": text[:40],
                        "est_s": round(est, 1),
                        "avail_s": round(window, 1),
                        "target_chars": max(8, int(window / (est / max(len(text), 1)))),
                        "no": line.no,
                    }
                )
        else:
            anchor = _anchor_of_quote(line.quote, transcripts)
            if anchor is not None:
                number, a_start, a_end = anchor
                if (number, a_start) in seen_anchors:
                    anchor = None  # 同锚降级：第二句按无锚续写
                    deduped += 1
                else:
                    seen_anchors.add((number, a_start))
            if anchor is not None:
                limit_by_ep = durations.get(number, 0.0)
                prev_end = cursor_by_ep.get(number)
                # 无锚句可能已把锚窗吃到过半：锚句 start 顺延到前尾之后（不倒序），
                # end 不早于 start+估算（文案短时保住锚窗剩余，长时按实测延展）
                start = max(a_start, prev_end) if prev_end is not None else a_start
                # 允许一段跨集（业主 2026-12-09 裁决）：可用窗口＝本集剩余 + 下一集整集。
                # 最后一集没有下一集，装不下就进 overs 让模型收短——不再把 end 钳在集尾
                # 压成零长度（零长度段渲染期直接被丢，文案在时间轴上整段消失）。
                nxt = _next_episode(number, durations)
                avail = limit_by_ep - start + (durations.get(nxt, 0.0) if nxt else 0.0)
                # 起点钉在本集内：本集铺满后 start 不再往后累加，否则会一路漂到集外
                # （实测 5 句连着漂到 127.91s，判「起点超界」三轮全废）。
                if limit_by_ep:
                    start = min(start, limit_by_ep)
                end = max(a_end, start + est)
                if est > avail + _BUDGET_TOL_S:
                    overs.append(
                        {
                            "text": text[:40],
                            "est_s": round(est, 1),
                            "avail_s": round(avail, 1),
                            "target_chars": max(
                                8, int(avail / (est / max(len(text), 1)))
                            ),
                        }
                    )
            elif placed:
                last = placed[-1]
                number, start = last.episode, last.end
                limit_by_ep = durations.get(number, 0.0)
                est = estimate_duration(text)
                if limit_by_ep:
                    start = min(start, limit_by_ep)  # 起点不漂出本集
                # 集尾剩余装不下整句：顺延到下一集开头（业主 2026-12-09 裁决允许一段
                # 跨集）。绝不压成零长度——end==start 的段在渲染期被 end<=start 直接
                # 丢弃，文案在时间轴上整段消失（现存文案实测 5 句塌成 80.55–80.55）。
                # 已是最后一集（无下一集）则保留 end 越过集尾：验收层记跨集 soft，
                # 渲染期按集裁窗。
                tail_overflow = False
                if limit_by_ep and start + est > limit_by_ep:
                    nxt = _next_episode(number, durations)
                    if nxt is not None:
                        number, start = nxt, 0.0
                        limit_by_ep = durations.get(nxt, 0.0)
                    else:
                        tail_overflow = True  # 最后一集：保留越过集尾
                end = start + est
                if limit_by_ep and not tail_overflow:
                    end = min(end, limit_by_ep)
            else:
                number = transcripts[0][0] if transcripts else 1
                start, end = 0.0, min(
                    estimate_duration(text), durations.get(number, 0.0)
                )
        placed.append(
            ScriptSegment(
                episode=number,
                start=round(start, 2),
                end=round(end, 2),
                text=text,
                highlight=line.highlight,
                emo=line.emo,
            )
        )
        cursor_by_ep[number] = max(cursor_by_ep.get(number, 0.0), end)
    hook_line = flow.hook
    hook = hook_line.text.strip()
    if len(hook) < _HOOK_MIN_CHARS and hook_line.alt is not None:
        alt = hook_line.alt.text.strip()
        if len(alt) >= len(hook):
            hook = alt  # 多候选挑优：首选无效（空/过短）备选接管
    hook = hook or (placed[0].text if placed else "")
    cta = flow.cta.text.strip()
    return Script(hook=hook, segments=placed, cta=cta), overs, deduped, invalid_nos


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
    script, overs, deduped, invalid_nos = _flow_to_script(flow, episode_inputs, candidates)
    return script, overs, deduped, clamped, invalid_nos


def _audit_hard(
    attempts: list[dict[str, Any]],
    script: Script,
    transcript: list[dict[str, Any]],
    durations: dict[int, float],
    prior_texts: list[str] | None,
) -> list[Finding]:
    """硬规则审查：结论写进 attempts，返回 hard 违例（空=干净）。"""
    report = narration_audit.audit_script(
        script, transcript, episode_durations=durations, prior_texts=prior_texts
    )
    hard_fails = [f for f in report.findings if f.severity == "hard" and not f.passed]
    attempts[-1]["audit"] = {
        "hard": [f.rule_id for f in hard_fails],
        "soft": [f.rule_id for f in report.findings if f.severity == "soft" and not f.passed],
    }
    if hard_fails:
        attempts[-1]["audit_quotes"] = [f.prompt_quote or "" for f in hard_fails]
        attempts[-1]["audit_details"] = [
            f"{f.message}（{f.fix_hint or '按规则修正'}）" for f in hard_fails
        ]
        attempts[-1]["rewrite_feedback"] = [
            f"- 规则 {rule}：{detail}"
            for rule, detail in zip(
                attempts[-1]["audit_quotes"],
                attempts[-1]["audit_details"],
                strict=True,
            )
        ]
    return hard_fails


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
) -> _GateOutcome:
    """语义闸链（顺序：跨片避重 → 预算 → 复述 → 六维评审）。

    各闸的批注/记录**无条件写进 attempts**（观测面不缺账），拒稿只在
    ``semantic_left`` 时发生（最后一轮强制采纳带批注——软信号不挡片）。
    返回裁决；rejected=True 时主循环消耗一次语义预算。"""
    # 跨片避重闸（W9）：与近期成稿 3-gram 过似 → 换表达重写（prompt 已注入
    # <past_copy> 基准，闸是验收兜底——两层缺一不可）。
    if past_copies:
        draft_text = "\n".join(seg.text for seg in script.segments)
        if diversity.too_similar(draft_text, past_copies):
            attempts[-1]["diversity_overlapped"] = True
            if semantic_left:
                attempts[-1]["rejected_by"] = "diversity"
                attempts[-1]["rewrite_feedback"] = [
                    "- 与近期成稿表达过似：换开头方式与组织结构重写，"
                    "事实与取材不变（基准已附在题目上方，先读再写）"
                ]
                return _GateOutcome(rejected=True, rejected_by="diversity")
    # 预算闸（先排片后成稿）：画面装不下的句子生成期退回收短
    if overs and semantic_left:
        attempts[-1]["rejected_by"] = "budget"
        attempts[-1]["rewrite_feedback"] = [
            f"- 「{item['text']}…」估算 {item['est_s']}s，画面窗只有 "
            f"{item['avail_s']}s（约 {item['target_chars']} 字）——收短到 "
            f"{item['target_chars']} 字左右，删修饰不删事实"
            for item in overs
        ]
        return _GateOutcome(rejected=True, rejected_by="budget")
    attempts[-1]["budget_overs"] = overs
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
                attempts[-1]["rewrite_feedback"] = items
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
            attempts[-1]["judge"] = {
                "total": total,
                "suggestion": str(verdict.get("suggestion") or "").strip(),
                "tier": (
                    "clean"
                    if total >= _JUDGE_NOTE_BELOW
                    else ("note" if total >= _JUDGE_REJECT_BELOW else "reject")
                ),
            }
            if total < _JUDGE_REJECT_BELOW and semantic_left:
                suggestion = str(verdict.get("suggestion") or "").strip()
                attempts[-1]["rejected_by"] = "judge"
                attempts[-1]["rewrite_feedback"] = (
                    [f"- 评审建议：{suggestion}"] if suggestion else []
                )
                return _GateOutcome(rejected=True, rejected_by="judge")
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
            attempt_trace: dict[str, Any] = {"error": f"{type(exc).__name__}: {exc}"}
            if raw is not None:
                attempt_trace["raw"] = raw
            attempts.append(attempt_trace)
            if isinstance(exc, LlmUnavailable) and attempt < _MAX_ATTEMPTS - 1:
                delay = _RETRY_BACKOFF_S[min(attempt, len(_RETRY_BACKOFF_S) - 1)]
                logger.warning(
                    "LLM 网络类失败，%.0fs 后重试 (%d/%d)", delay, attempt + 1, _MAX_ATTEMPTS
                )
                time.sleep(delay)
            continue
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
        attempts.append(
            {"raw": raw, "accepted": True, "segments_kept": len(script.segments)}
        )
        if deduped:
            attempts[-1]["anchor_deduped"] = deduped
        if clamped:
            attempts[-1]["highlights_clamped"] = clamped
        if invalid_nos:
            # 号写错不是「差不多能过」：不退回重写，这句会静默变成无锚续写，
            # 落到它不该落的位置（旧链路最难查的一类漂移）。这里既记账也写反馈。
            bad = "、".join(str(no) for no in dict.fromkeys(invalid_nos))
            upper = candidates[-1].number if candidates else 0
            attempts[-1]["candidate_no_invalid"] = invalid_nos
            attempts[-1]["rewrite_feedback"] = [
                f"- 段号 {bad} 用不上（不在 1–{upper} 的选段表里，或位置已经过去了）："
                f"改成表里靠后的号，或整句并入相邻段的解说"
            ]
        if _audit_hard(attempts, script, transcript, durations, prior_texts):
            script = None
            continue
        semantic_left = (
            semantic_rejections < _MAX_SEMANTIC_REJECTS
            and attempt < _MAX_ATTEMPTS - 1
        )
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
        )
        if gate.rejected:
            semantic_rejections += 1
            script = None
            continue
        dump_trace(trace_path, {"attempts": attempts, "script": script.model_dump()})
        return script
    tail = attempts[-1] if attempts else {}
    raise ValueError(f"整篇线 {_MAX_ATTEMPTS} 轮未产出合格解说（最后状态：{tail}）")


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
