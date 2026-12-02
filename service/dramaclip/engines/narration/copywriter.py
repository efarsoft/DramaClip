"""逐槽文案编剧：编排器给出"这个画面段要说什么"，本模块让模型把话说出来。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from dramaclip.engines import llm_prompts
from dramaclip.engines.genre_taxonomy import genre_emphasis_block
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key, trace_path
from dramaclip.engines.narration import casting, conversion, scriptwriter, story_contract
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    StorySpine,
    TimelineSegment,
)
from dramaclip.engines.narration.prompt_rules import assemble as _assemble_rules
from dramaclip.engines.narration.prompt_rules import render_quote as _render_quote
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.semantic.llm_client import LlmClient, LlmUnavailable, client_for

logger = logging.getLogger(__name__)

COPY_LLM_TIMEOUT_S = 240.0  # 与编剧同量级：多槽位成稿实测可达 100s+
_MAX_LINE_CHARS = 60
# 超短的全部文案就一两条：60 字/段的分段阅读规则套在它身上会逼出 6 秒残件
# （首版实测）——时长让位（业主裁决 2026-09-29），字数由内容讲完为止决定。
_ULTRA_SHORT_LINE_CHARS = 240
_OVERSIZE_TOLERANCE = 1.2  # 容忍 20% 溢出，再长即判不合格重问
_ATTEMPTS = 2
# 端点停顿窗口常在分钟级（2026-10-06 真机：连续两波 >240s 的字节间停顿整条报废）：
# 网络类失败退避后再试，别背靠背撞同一堵墙。格式类失败（模型手滑）不退避。
_COPY_RETRY_BACKOFF_S = (15.0, 30.0)


def _line_cap_of(mode: str) -> int:
    return _ULTRA_SHORT_LINE_CHARS if mode == "ultra_short_hook" else _MAX_LINE_CHARS


# 注册表/可编辑 UI 的缺省文本（通用 60 字档）。运行时按模式组装见 _structure_prompt——
# 超短不设 60 字帽（时长让位），但可编辑覆盖仍按单键单默认文本管理。
# 旧 _STRUCTURE_PROMPT 常量已移除：运行期用 _structure_prompt(mode)，
# 缺省见 _COPY_STRUCTURE_DEFAULT。



def _structure_prompt(mode: str, *, partial: bool = False) -> str:
    """结构指令按模式组装；``partial`` 表示只重写目标槽，不交全稿。"""
    task = (
        "只写下面标记「重写本槽」的槽位；其余槽位是上下文，不要出现在输出里。"
        if partial
        else "为每个槽位各写一条解说文案。"
    )
    cover = (
        "只输出标记「重写本槽」的槽位，一个不少、一个不多"
        if partial
        else "{lines_cover_all_slots}"
    )
    self_check = (
        "只回标记槽位，id 一个不少、一个不多；"
        if partial
        else "槽位 id 一个不少、一个不错位；"
    )
    return _assemble_rules(
        "【身份与边界】\n"
        "你是这部剧的解说编剧。你看到的只有：每个槽位的「角色」「要做的事」、它覆盖的画面区间、区间内的台词与画面实据。集外、区外的事一概不知，也不要补。\n"
        "【任务】\n"
        + task
        + "\n【输出】\n"
        '只输出 JSON：{"lines": [{"id": "槽位id", "text": "解说文案"}]}，'
        "不要其他文字。\n"
        "【硬约束（代码校验，违反即重写）】\n"
        "- " + cover + "\n"
        # 行帽句走注册表模板（5.1）：与 copy_audit 的审查引用同源，措辞漂移不再静默
        + "- "
        + _render_quote("copy_line_cap", cap=str(_line_cap_of(mode)))
        + "\n- {slot_contract}\n"
        # 编造禁令/条尾半句钩/「念着拗口」三簇已由基本功层（FUND_BASE
        # 纪律 + SLOT 手艺卡）逐字承担——同一指令在一份 system 里出现
        # 两三遍不提高遵从率，只摊薄其它规则的注意力（2026-11-04 审查 #8）。
        "【软约束（评分扣分）】\n"
        "- {no_same_ending_adjacent}；\n"
        "- {core_motif_cap}\n"
        "【交稿前自检】\n"
        "- " + self_check + "\n"
        "- 每条念一遍，拗口、书面腔、总结腔的句子重写。"
    )


_COPY_STRUCTURE_DEFAULT = _structure_prompt("")  # 可编辑 UI 缺省；运行期复用带人设的好版本


def system_prompt(
    settings: dict[str, str], mode: str = "", *, partial: bool = False
) -> str:
    """真正发出去的 system：结构指令 + 与编剧共用的那一层基本功。

    基本功层必须在调用时拼：导入期拼死等于让「基本功」那张卡对填词不起作用。
    结构指令按模式组装（行长上限随模式走），缺省走通用 60 字档。
    ``partial``：局部重写只要求目标槽，不把全稿再生成一遍。
    """
    overrides = llm_prompts.overrides_from(settings)
    structure = overrides.get("prompt.copywriter_system") or _structure_prompt(
        mode, partial=partial
    )
    if overrides.get("prompt.copywriter_system") and mode:
        # 覆盖文本是 60 字档缺省的快照：编辑过的 system 不再随模式重拼，超短
        # 的 240 字帽会静默失效（6 秒残件教训倒放）——覆盖之上补一行模式帽并
        # 声明优先级，覆盖自由度与模式安全两全（2026-11-04 审查 #6）。
        structure = (
            structure
            + "\n（当前模式 "
            + mode
            + f"：每条不超过 {_line_cap_of(mode)} 字——若与上文行帽冲突，以本行为准。）"
        )
    if overrides.get("prompt.copywriter_system") and partial:
        structure = (
            structure
            + "\n【本次只改局部】只输出标记「重写本槽」的槽位；其余槽位是上下文，"
            "不要出现在输出里。"
        )
    return structure + scriptwriter.fundamentals_layer(overrides, scope="slot", mode=mode)


def _slot_block(
    texts: list[NarrationText],
    segments: list[TimelineSegment],
    material: casting.MaterialByEpisode,
    target_ids: set[str] | None = None,
) -> str:
    """每个槽位一段：职责 + 它压在的画面区间 + **它那一集**区间内的台词与画面实据。

    ``target_ids`` 给定时只把这些槽标成「重写本槽」，其余槽给已有文案作上下文，
    模型只许改目标槽——复述缺口通常只落在一两句，全稿重写会顺手改坏本来通过的部分。
    """
    by_id = {segment.narration_id: segment for segment in segments if segment.narration_id}
    lines: list[str] = []
    for text in texts:
        segment = by_id.get(text.id)
        if segment is None:
            raise ValueError(f"槽位 {text.id} 没有配对画面段：编排器漏写 narration_id")
        try:
            pool = casting.dialogue_of(material, segment.episode_id)
            label = casting.label_of(material, segment.episode_id)
        except ValueError as exc:
            # 缺键是装配漏了一集，不是"这一集没台词"：点名到槽位，否则错误串里只有
            # 一个 uuid，运维看不出是哪一条片的哪一段。
            raise ValueError(f"槽位 {text.id}：{exc}") from exc
        target = target_ids is None or text.id in target_ids
        budget_note = (
            f"｜本槽硬上限 {text.char_budget} 字，写超整条作废"
            if text.char_budget is not None
            else ""
        )
        if target_ids is not None and not target:
            lines.append(
                f"[{text.id}] 角色：{text.role or '未标注'}｜已完成文案（上下文，不要重写）："
                f"{text.text}"
            )
            continue
        marker = "重写本槽｜" if target_ids is not None else ""
        head = (
            f"[{text.id}] {marker}角色：{text.role}｜要做的事：{text.brief}{budget_note}"
            if text.role
            else f"[{text.id}] 要做的事：{text.brief}{budget_note}"
        )
        lines.append(head + (f"｜本槽事实：{text.fact}" if text.fact else ""))
        lines.append(f"  取材：{label}，画面区间：{segment.start:.1f}-{segment.end:.1f}s")
        inside = [
            seg for seg in pool if seg.start < segment.end and seg.end > segment.start
        ]
        if inside:
            # 声纹标签随行（多人对手戏引原话不张冠李戴）；无分离数据时照旧
            tagged = any(seg.speaker for seg in inside)
            lines.append(
                "  区间内台词（[角色X] 是声纹标签，同一标签即同一人，"
                "写文案换成你推断的真名）：" if tagged else "  区间内台词："
            )
            lines.extend(
                f"    {f'[{seg.speaker}] ' if seg.speaker else ''}"
                f"{scriptwriter.clock(seg.start)}-{scriptwriter.clock(seg.end)} "
                f"{seg.text.strip()}"
                for seg in inside
            )
        else:
            lines.append("    （该区间无台词转写：只按职责与前后槽位写，不得编造具体情节）")
        # 语义层声画对位（P2c·文画咬合）：区间内的画面轨帧逐条给到该槽位——
        # 文案说的画面必须是这几帧里的实据，不是全集画面轨里模型自己挑。
        # 缺集在上方 dialogue_of 已点名抛错，这里键必在。
        frames = material[segment.episode_id].frames_in(segment.start, segment.end)
        if frames:
            lines.append(
                "  区间内画面轨（画面描写必须与这些实据一致；"
                + scriptwriter.VISUAL_TEXT_OVERLAY_RULE
                + "）："
            )
            lines.extend(
                f"    {scriptwriter.format_frame_line(frame)}" for frame in frames
            )
        else:
            lines.append("    （该区间无画面轨：画面描写维持台词锚定，不得编造镜头细节）")
    return "\n".join(lines)


def _sanitize(
    raw: Any,
    texts: list[NarrationText],
    limit: int,
    target_ids: set[str] | None = None,
) -> dict[str, str]:
    """按 id 取用，绝不按位置推断；漏答、空答、超长都算没答，交由调用方重试或抛。

    超长判据逐槽取 min(全局帽, 槽位 char_budget)：cross 桥段的空隙预算由编排层
    算好挂槽上（brief 是劝，char_budget 是闸）——全局帽放行的 60 字在 5s 空隙里
    出不了片，写超要在填词期就重试，不能拖到合成期才判死整条方案。

    ``target_ids`` 给定时只验收这些槽（局部重写），上下文槽的旧文案不参与缺槽判。
    """
    lines = raw.get("lines") if isinstance(raw, dict) else None
    if not isinstance(lines, list):
        raise ValueError("编剧未返回 lines 数组")
    wanted = {
        text.id: text
        for text in texts
        if target_ids is None or text.id in target_ids
    }
    got: dict[str, str] = {}
    for item in lines:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id", "")).strip()
        value = repair_narration(str(item.get("text", "")).strip())
        if key not in wanted or value == "":
            continue
        budget = wanted[key].char_budget
        slot_limit = min(limit, budget) if budget is not None else limit
        if len(value) > slot_limit:
            raise ValueError(f"槽位 {key} 文案 {len(value)} 字，超过上限 {slot_limit} 字")
        got[key] = value
    missing = [text.id for text in wanted.values() if text.id not in got]
    if missing:
        raise ValueError(f"编剧漏了 {len(missing)} 个槽位：{', '.join(missing)}")
    _reject_metanarrative(got)
    _reject_duplicate_lines(got)
    return got


def _reject_duplicate_lines(filled: dict[str, str]) -> None:
    """跨槽整句复读硬闸（v0.2.5 7.2 实锤：mono「被看的，就是我」×2）：剥标点后
    同一句在两个槽位出现=同句式复读，第二处挤掉新信息位。ValueError 原文经
    「上一稿被判无效」通道进下一轮 prompt（:298 同款），重掷自动带上下文。
    延迟 import audit 与 _reject_metanarrative 同款（模块加载期无环）。
    """
    from dramaclip.engines.narration.audit import _PUNCT_RE  # noqa: PLC0415

    seen: dict[str, str] = {}
    for key, text in filled.items():
        normalized = _PUNCT_RE.sub("", text)
        if not normalized:
            continue
        if normalized in seen:
            raise ValueError(
                f"槽位 {key} 与槽位 {seen[normalized]} 整句复读：「{text[:24]}」——"
                "重复句保留首次出现，其余改写换角度（谁做了什么/数字怎么变）或删除"
            )
        seen[normalized] = key


def _reject_metanarrative(filled: dict[str, str]) -> None:
    """逐槽生产链的元叙述硬闸：prompt 零容忍，但离线 review_copy 只在网关/工具跑，
    生产填词链此前只验行长与 id 覆盖——一句带「镜头/素材」的槽位文案会直接进 TTS。
    延迟 import audit：audit 对本模块的引用也在函数内，模块加载期无环。
    """
    from dramaclip.engines.narration.audit import _METANARRATIVE_RE  # noqa: PLC0415

    for key, text in filled.items():
        hit = _METANARRATIVE_RE.search(text)
        if hit:
            raise ValueError(
                f"槽位 {key} 出现元叙述「{hit.group(0)}」：禁止提及镜头/画面/素材/转写（零容忍）"
            )


def _spine_block(spine: StorySpine | None) -> str:
    """把选题期定型的事实脊柱给文案链：只说事实，不规定句式或写法。"""
    if spine is None:
        return ""
    return (
        "\n\n【故事事实·全篇以此为准，措辞自由，不许改事实】\n"
        f"主角：{spine.protagonist}\n"
        f"他要什么：{spine.goal}\n"
        f"对手关系：{spine.counterpart}\n"
        f"交易：{spine.transaction}\n"
        f"反转：{spine.turn}\n"
        f"结尾悬念：{spine.cliffhanger}\n"
        f"人物表（统一称呼，不要另起外号）：{'、'.join(spine.cast) or '未提供'}"
        + story_contract.asset_block(spine)
    )


def build_copy_request(
    plan: PlanData,
    material: casting.MaterialByEpisode,
    settings: dict[str, str],
    *,
    mode_label: str,
    angle_block: str,
    rewrite_notes: str = "",
    target_ids: set[str] | None = None,
) -> tuple[str, str]:
    """纯函数：组装逐槽文案链路的 (system, user) 提示词，不调用 LLM。

    与 write_plan_copy 同源——审计/回放工具拿到的是真实发出去的提示词。
    """
    project_name = str(settings.get("_project_name") or "").strip()
    if not project_name:
        raise ValueError("缺少项目名：编剧需要剧名作为称谓")
    genre = str(settings.get("_genre") or "").strip()
    directives = str(settings.get("_style_directives") or "").strip()
    user_prompt = (
        f"项目：{project_name}"
        + (f"（题材：{genre}）" if genre else "")
        + f"\n模式：{mode_label}"
        + genre_emphasis_block(genre)
        + angle_block
        + _spine_block(plan.spine)
        + "\n文案槽位：\n"
        + _slot_block(plan.narration_texts, plan.timeline, material, target_ids)
        + (
            "\n\n只重写标记「重写本槽」的槽位；其余槽位是上下文，不许改一个字。"
            if target_ids is not None
            else ""
        )
        + (f"\n\n解说风格要求：{directives}" if directives else "")
        + (
            f"\n\n【文案重写反馈】上一稿闭卷复述不达标：{rewrite_notes}。"
            "重写目标：让没看过的人读完后能说清谁、要什么、钱/物从谁到谁、"
            "此刻还悬着什么；在此基础上删冗余、拆长句，不换故事。"
            if rewrite_notes
            else ""
        )
    )
    system = system_prompt(settings, mode=plan.mode, partial=target_ids is not None)
    return system, user_prompt


def _attach_copy_defects(plan: PlanData) -> PlanData:
    """终稿逐槽审查快照（A1）：槽位覆盖/行长/元叙述一次算清，随方案落库。"""
    from dramaclip.engines.narration.copy_audit import review_copy  # noqa: PLC0415

    times = {seg.narration_id: seg for seg in plan.timeline if seg.narration_id}
    slots = []
    for text in plan.narration_texts:
        seg = times.get(text.id)
        slots.append(
            {
                "id": text.id,
                "task": text.brief,
                "start": seg.start if seg else 0.0,
                "end": seg.end if seg else 0.0,
                "lines": [],
            }
        )
    report = review_copy(
        [{"id": text.id, "text": text.text} for text in plan.narration_texts],
        slots,
        mode=plan.mode,
    )
    return plan.model_copy(update={"defects": report.defect_rows()})


def write_plan_copy(
    plan: PlanData,
    material: casting.MaterialByEpisode,
    settings: dict[str, str],
    *,
    mode_label: str,
    angle_block: str,
    trace_dir: Path | None = None,
    rewrite_notes: str = "",
    target_ids: list[str] | None = None,
) -> PlanData:
    """填满 plan 的旁白槽位并置 planner=llm_script；任何不合格都抛异常。

    ``target_ids`` 只用于局部重写：只验收并替换这些槽，其余槽保留原稿；空表按
    全量处理，不静默变成「什么都不改」。
    """
    if not plan.narration_texts:
        return plan
    target_set = set(target_ids) if target_ids else None
    if target_set is not None:
        unknown = target_set - {text.id for text in plan.narration_texts}
        if unknown:
            raise ValueError(f"局部重写点名了不存在的槽位：{', '.join(sorted(unknown))}")
    # 顺序要紧：未配置必须先于「缺少项目名」抛出，否则报错指向错的门。
    llm = client_for(settings, min_timeout_s=COPY_LLM_TIMEOUT_S, site="解说文案")
    project_name = str(settings.get("_project_name") or "").strip()
    if not project_name:
        raise ValueError("缺少项目名：编剧需要剧名作为称谓")
    # 行长上限按模式：超短的全部文案就这一两条，60 字/段的分段阅读规则套在它身上
    # 会逼出 6 秒残件（首版实测）——给它 4 倍空间，密度由 brief 的效果要求保证。
    line_cap = _line_cap_of(plan.mode)
    system, user_prompt = build_copy_request(
        plan,
        material,
        settings,
        mode_label=mode_label,
        angle_block=angle_block,
        rewrite_notes=rewrite_notes,
        target_ids=target_set,
    )
    attempts: list[dict[str, Any]] = []
    filled: dict[str, str] | None = None
    round_prompt = user_prompt
    for round_index in range(_ATTEMPTS):
        try:
            set_prompt_key("prompt.copywriter_system")
            raw = llm.chat_json(system, round_prompt, temperature=0.75)
            filled = _sanitize(
                raw,
                plan.narration_texts,
                int(line_cap * _OVERSIZE_TOLERANCE),
                target_set,
            )
        except (LlmUnavailable, ValueError, TypeError, KeyError) as exc:
            attempts.append({"error": f"{type(exc).__name__}: {exc}"})
            if isinstance(exc, LlmUnavailable) and round_index < _ATTEMPTS - 1:
                delay = _COPY_RETRY_BACKOFF_S[
                    min(round_index, len(_COPY_RETRY_BACKOFF_S) - 1)
                ]
                logger.warning(
                    "LLM 网络类失败，%.0fs 后重试 (%d/%d)", delay, round_index + 1, _ATTEMPTS
                )
                time.sleep(delay)
            elif isinstance(exc, ValueError) and round_index < _ATTEMPTS - 1:
                # 违例反馈注入（编剧链 _FORMAT_REINFORCEMENT 同款纪律）：原样
                # 重发同一 prompt 等于期待模型原样再犯——超长/漏槽/元叙述这些
                # _sanitize 硬闸的具体违例必须喂回去，第二轮才有得改。
                round_prompt = user_prompt + (
                    f"\n\n【上一稿被判无效，原因】{exc}\n"
                    "这一稿必须避开该问题：超长的槽位删到字数上限内、漏掉的槽位"
                    "补齐、元叙述词（镜头/画面/素材类）换成故事内的表述；"
                    "按原要求完整输出全部槽位。"
                )
            continue
        attempts.append({"raw": raw, "accepted": True})
        break
    if filled is not None:
        filled, repair = _repair_closing(plan, filled, llm)
        if repair is not None:
            attempts.append(repair)
    stamp_time = time.strftime("%m%d_%H%M%S")
    dump_trace(
        trace_path(trace_dir, f"llm_copy_{plan.mode}_{stamp_time}.json"),
        # user 记最后一轮实际发出的 prompt：违例反馈注入后与首轮不同，
        # 审计/回放要看到真实发出去的版本（build_copy_request 契约同义）。
        {"system": system, "user": round_prompt, "attempts": attempts},
    )
    if filled is None:
        detail = "；".join(str(item["error"]) for item in attempts)
        raise ValueError(f"编剧未产出合格文案：{detail}")
    filled_plan = plan.model_copy(update={
        "narration_texts": [
            text.model_copy(update={"text": filled[text.id]})
            if target_set is None or text.id in target_set
            else text
            for text in plan.narration_texts
        ],
        "planner": "llm_script",
    })
    return _attach_copy_defects(filled_plan)


_CLOSING_REPAIR_SYSTEM = (
    "你是短剧解说收尾修写器：只重写给定的一句收尾，保留其悬念缺口与信息，"
    "结尾补上指向看全集的转化引导。只输出 JSON，不要其他文字。"
)


def _repair_closing(
    plan: PlanData, filled: dict[str, str], llm: LlmClient
) -> tuple[dict[str, str], dict[str, Any] | None]:
    """收尾槽缺「看全集」转化指令时定向重写一次（落库前代码兜底）。

    2026-10-13 真机：cross 收尾写了合格的留缺口（「往下看，这笔账…」）却没带转化
    指令，整条方案被门禁标 draft——一句收尾废掉全稿成本太高。重写仍不合格则保留
    原稿，交由门禁照常拦截（行为与修复前一致）。
    """
    if plan.mode == "raw_clip" or not plan.timeline:
        return filled, None
    closing_id = plan.timeline[-1].narration_id
    if closing_id is None or closing_id not in filled:
        return filled, None
    original = filled[closing_id]
    if not conversion.cta_missing(original):
        return filled, None
    # 单句定向任务不背整套成稿 system（结构指令+FUND 全卡稀释焦点也费 token）；
    # 行帽取该槽 char_budget（收尾 brief 常为 15 字档），不再用全局 60 字帽
    # ——修复产物比 brief 允许的长 4 倍就失去了修复意义（2026-11-04 审查 #7）。
    closing_text = next(
        (item for item in plan.narration_texts if item.id == closing_id), None
    )
    budget = (
        int(closing_text.char_budget)
        if closing_text is not None and closing_text.char_budget
        else 15
    )
    prompt = (
        f"你写的收尾文案缺「指向看全集」的转化引导。原稿：{original}\n"
        f"重写这一句：保留悬念缺口与既有的冲突信息，结尾必须包含「全集」或「点进去」"
        f"字样（如「想看这笔账怎么算清，点击左下角看全集」）；不超过 {budget} 字；"
        "禁「关注/点赞/二维码」；不得编造转写外情节。"
        '只输出 JSON：{"text": "重写后的收尾"}'
    )
    try:
        set_prompt_key("narration.closing_repair")
        raw = llm.chat_json(_CLOSING_REPAIR_SYSTEM, prompt, temperature=0.75)
        text_raw = raw.get("text") if isinstance(raw, dict) else None
        text = repair_narration(str(text_raw or "").strip())
        from dramaclip.engines.narration.audit import _METANARRATIVE_RE  # noqa: PLC0415

        if _METANARRATIVE_RE.search(text):
            return filled, {"closing_repair_failed": original}
    except (LlmUnavailable, ValueError, TypeError, KeyError):
        return filled, {"closing_repair_failed": original}
    oversize_cap = int(budget * _OVERSIZE_TOLERANCE)
    if text and len(text) <= oversize_cap and not conversion.cta_missing(text):
        return {**filled, closing_id: text}, {
            "closing_repair": {"original": original, "repaired": text}
        }
    return filled, {"closing_repair_failed": original}
