"""整篇线落位：把模型写的句子铺到时间轴上（按号优先，引文/光标兜底）。

**为什么单独成模块**：落位是「句子 → 画面窗口」这一件事，按号链与引文链只是它的
两种输入形态。和提示词组装、闸链、trace 混在一个文件里时，行帽只能靠记账欠着
（`flow_writer._flow_to_script` 已记 149 行）。本模块只管落位，不认识 LLM、不认识闸。

**B 方案（业主 2026-12-10 裁决）：超窗句降级不删句**。旧行为「超窗 → 拒稿让模型
收短」实测三处失灵：模型不会算字数（4.4s 的窗写了 28 字）、最后一轮 ``semantic_left``
为假时超窗句照样带批注进成片、收短会删掉事实。现在按顺序兜底：

1. **借空隙**（kind=borrowed）：估算时长超出候选窗，但同集里到「模型下一个真正
   用到的段」起点之前还有空隙 → 窗口顺延到装得下。不越集尾、不压下一段。
2. **降级无锚续写**（kind=degraded）：借不到就跟着光标走（与无号句同一套落位），
   位置不再对应它被写出来的那段画面，留痕。
3. **弃段**（kind=dropped）：连光标之后都放不下（最后一集且已到集尾）→ 这句不铺，
   记账。宁可少一句，也不让它落在没有画面的地方被渲染期裁掉半句。

三档都不删句、不静默丢事实，且都写进 ``overs``（带 kind）供 trace 与下一轮反馈。
"""

from __future__ import annotations

import difflib
from typing import Any

from dramaclip.engines.narration.candidates import Candidate
from dramaclip.engines.narration.pace import estimate_duration
from dramaclip.engines.narration.scriptwriter import Script, ScriptSegment

_FUZZY_ANCHOR_RATIO = 0.55
_BUDGET_TOL_S = 0.5  # 预算判定容差：小超不退稿（渲染期收短兜底够用）
_HOOK_MIN_CHARS = 6  # 首选钩子低于此字数视为无效，备选候选接管
_HOOK_WEAK_PREFIXES = ("你好", "大家好", "哈喽", "嗨", "我是", "今天给大家", "欢迎来到")
_HOOK_CONCRETE_HINTS = (
    "死", "命", "钱", "债", "救", "杀", "骗", "跪", "打", "离", "婚",
    "真相", "秘密", "为什么", "怎么会", "竟然", "没想到",
)


def _hook_rank(text: str) -> tuple[int, int, int, int]:
    """候选钩子排序：非寒暄 > 长度有效 > 具体冲突词多 > 更长；平局保留首选。"""
    cleaned = text.strip()
    if not cleaned:
        return (-1, -1, 0, 0)
    clean = 0 if cleaned.startswith(_HOOK_WEAK_PREFIXES) else 1
    valid = int(len(cleaned) >= _HOOK_MIN_CHARS)
    concrete = sum(1 for hint in _HOOK_CONCRETE_HINTS if hint in cleaned)
    return (clean, valid, concrete, len(cleaned))


def transcript_index(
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


def next_episode(number: int, durations: dict[int, float]) -> int | None:
    """紧邻且有时长的下一集：缺时长的集铺不了轴，跳过。没有则 None。"""
    for ep in sorted(durations):
        if ep > number and durations[ep] > 0:
            return ep
    return None


def anchor_of_quote(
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


def used_plan(flow: Any, by_no: dict[int, Candidate]) -> dict[int, float]:
    """号 → 同集里「模型下一个真正用到的段」的起点（没有则 inf）。

    借空隙的上界必须是**模型要用**的下一段，而不是表里的下一段：表里没被选中的
    段本来就不铺，借到它前面不会压到任何东西；借过头压到自己要用的段才是事故。
    """
    order: list[Candidate] = []
    seen: set[int] = set()
    for line in flow.segments:
        cand = by_no.get(line.no) if line.no is not None else None
        if cand is not None and cand.number not in seen:
            seen.add(cand.number)
            order.append(cand)
    plan: dict[int, float] = {}
    for i, cand in enumerate(order):
        nxt = next(
            (c.start for c in order[i + 1 :] if c.episode_number == cand.episode_number),
            None,
        )
        plan[cand.number] = nxt if nxt is not None else float("inf")
    return plan


def _fit_on_candidate(
    cand: Candidate,
    est: float,
    durations: dict[int, float],
    cap_start: float,
) -> tuple[float, float, str]:
    """按号落位：装得下用真实起止；超窗先向同集空隙借；借不到交给调用方降级。

    返回 (start, end, kind)，kind ∈ {"", "borrowed", "degraded"}。
    """
    window = max(cand.end - cand.start, 0.0)
    if est <= window + _BUDGET_TOL_S:
        return cand.start, cand.end, ""
    ep_dur = durations.get(cand.episode_number, 0.0)
    cap = min(cap_start, ep_dur) if ep_dur > 0 else cap_start
    if cap - cand.start >= est - _BUDGET_TOL_S:
        return cand.start, round(min(cand.start + est, cap), 2), "borrowed"
    return cand.start, cand.end, "degraded"


def _spot_by_cursor(
    placed: list[ScriptSegment],
    est: float,
    durations: dict[int, float],
) -> tuple[int, float, float, bool]:
    """无锚续写：接在上一段之后；集尾装不下顺延下一集开头。

    返回 (集号, start, end, 是否越过最后一集集尾)。越过集尾=那里没有画面，
    调用方据此决定弃段。
    """
    last = placed[-1]
    number, start = last.episode, last.end
    limit_by_ep = durations.get(number, 0.0)
    if limit_by_ep:
        start = min(start, limit_by_ep)  # 起点不漂出本集
    tail_overflow = False
    if limit_by_ep and start + est > limit_by_ep:
        nxt = next_episode(number, durations)
        if nxt is not None:
            number, start = nxt, 0.0
            limit_by_ep = durations.get(nxt, 0.0)
        else:
            tail_overflow = True  # 最后一集：没有下一集可顺延
    end = start + est
    if limit_by_ep and not tail_overflow:
        end = min(end, limit_by_ep)
    return number, start, end, tail_overflow


def _spot_by_quote(
    line: Any,
    est: float,
    transcripts: list[tuple[int, float, float, str]],
    seen_anchors: set[tuple[int, float]],
    cursor_by_ep: dict[int, float],
    durations: dict[int, float],
    overs: list[dict[str, Any]],
) -> tuple[tuple[int, float, float] | None, int]:
    """引文对齐：quote → 锚窗。返回 (落位, 同锚去重数)。

    允许一段跨集（业主 2026-12-09 裁决）：可用窗口＝本集剩余 + 下一集整集；
    最后一集没有下一集，装不下就记进 overs（引文链没有候选表，无从借空隙）。
    """
    anchor = anchor_of_quote(line.quote, transcripts)
    if anchor is None:
        return None, 0
    number, a_start, a_end = anchor
    if (number, a_start) in seen_anchors:
        return None, 1  # 同锚降级：第二句按无锚续写
    seen_anchors.add((number, a_start))
    limit_by_ep = durations.get(number, 0.0)
    prev_end = cursor_by_ep.get(number)
    # 无锚句可能已把锚窗吃到过半：锚句 start 顺延到前尾之后（不倒序），
    # end 不早于 start+估算（文案短时保住锚窗剩余，长时按实测延展）
    start = max(a_start, prev_end) if prev_end is not None else a_start
    nxt = next_episode(number, durations)
    avail = limit_by_ep - start + (durations.get(nxt, 0.0) if nxt else 0.0)
    # 起点钉在本集内：本集铺满后 start 不再往后累加，否则会一路漂到集外
    # （实测 5 句连着漂到 127.91s，判「起点超界」三轮全废）。
    if limit_by_ep:
        start = min(start, limit_by_ep)
    end = max(a_end, start + est)
    if est > avail + _BUDGET_TOL_S:
        overs.append(
            {
                "kind": "over",
                "text": line.text.strip()[:40],
                "est_s": round(est, 1),
                "avail_s": round(avail, 1),
                "target_chars": max(8, int(avail / (est / max(len(line.text), 1)))),
            }
        )
    return (number, start, end), 0


def _fallback_spot(
    placed: list[ScriptSegment],
    est: float,
    durations: dict[int, float],
    transcripts: list[tuple[int, float, float, str]],
    drop_on_tail: bool = False,
) -> tuple[tuple[int, float, float] | None, bool]:
    """无锚落位：接上一段光标；还没有已铺段就从第一集开头起。返回 (落位, 是否弃段)。

    ``drop_on_tail`` 只对**按号链降级下来的句子**打开：它已经因为超窗被挪过一次，
    再落到最后一集集尾之外（那里没有画面，渲染期会把半句裁掉）就该弃段留痕。
    普通无锚句保持旧行为（越过集尾记账），不在本轮改动范围。
    """
    if placed:
        number, start, end, tail_overflow = _spot_by_cursor(placed, est, durations)
        if tail_overflow and drop_on_tail:
            return None, True
        return (number, start, end), False
    number = transcripts[0][0] if transcripts else 1
    return (number, 0.0, min(est, durations.get(number, 0.0) or est)), False


def _record(
    overs: list[dict[str, Any]],
    kind: str,
    text: str,
    est: float,
    window: float,
    no: int | None,
) -> None:
    overs.append(
        {
            "kind": kind,
            "text": text[:40],
            "est_s": round(est, 1),
            "avail_s": round(window, 1),
            "target_chars": max(8, int(window / (est / max(len(text), 1)))),
            "no": no,
        }
    )


def place_flow(
    flow: Any,
    episode_inputs: list[dict[str, Any]],
    candidates: list[Candidate] | None = None,
) -> tuple[Script, list[dict[str, Any]], int, list[int]]:
    """铺轴：**优先按候选号落位**，没有号才回落到引文对齐（S4）。

    返回 (script, 位置兜底明细, 同锚去重数, 无效段号列表)：
    - 位置兜底明细（overs）：borrowed 借空隙 / degraded 降级无锚 / dropped 弃段 /
      over 引文链越界——**没有一条会拒稿**，它们只记账并搭便车进下一轮反馈；
    - 同锚去重：同一段被第二个句子引用时，第二句降级为无锚续写；
    - 无效段号：给了号但表里没有（编号/编错集/位置已过去），该句降级走引文。
    """
    durations = {
        int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs
    }
    transcripts = transcript_index(episode_inputs)
    by_no = {item.number: item for item in (candidates or [])}
    plan = used_plan(flow, by_no)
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
        cand: Candidate | None = None
        if line.no is not None:
            found = by_no.get(line.no)
            if found is None:
                invalid_nos.append(line.no)
            elif found.number in used_nos:
                deduped += 1  # 同段重用＝复读，降级为无锚续写
            elif found.start < cursor_by_ep.get(found.episode_number, 0.0):
                # 号是对的但位置已经过去了（模型偶发跳序）：不能倒回去压盖已铺的段，
                # 也不能把 end 留成小于 start 的零长度段（渲染期直接丢，文案凭空消失）。
                invalid_nos.append(line.no)
            else:
                cand = found
                used_nos.add(found.number)
        spot: tuple[int, float, float] | None = None
        degraded = False
        if cand is not None:
            start, end, kind = _fit_on_candidate(
                cand, est, durations, plan.get(cand.number, float("inf"))
            )
            if kind == "degraded":
                degraded = True
                _record(overs, "degraded", text, est, cand.duration_s, line.no)
            else:
                if kind == "borrowed":
                    _record(overs, "borrowed", text, est, cand.duration_s, line.no)
                spot = (cand.episode_number, start, end)
        if spot is None and not degraded:
            quoted, dup = _spot_by_quote(
                line, est, transcripts, seen_anchors, cursor_by_ep, durations, overs
            )
            deduped += dup
            spot = quoted
        if spot is None:
            spot, dropped = _fallback_spot(
                placed, est, durations, transcripts, drop_on_tail=degraded
            )
            # 兜底只会在弃段时回空（_fallback_spot 契约）；空落位一并按弃段留痕
            if dropped or spot is None:
                _record(overs, "dropped", text, est, 0.0, line.no)
                continue
        number, start, end = spot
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
    if hook_line.alt is not None:
        alt = hook_line.alt.text.strip()
        if _hook_rank(alt) > _hook_rank(hook):
            hook = alt  # 多候选挑优：首选寒暄/过短时备选取更具体的一句
    hook = hook or (placed[0].text if placed else "")
    cta = flow.cta.text.strip()
    return Script(hook=hook, segments=placed, cta=cta), overs, deduped, invalid_nos
