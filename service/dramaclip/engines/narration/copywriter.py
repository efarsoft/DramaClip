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
from dramaclip.engines.narration import casting, scriptwriter, story_contract
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    StorySpine,
    TimelineSegment,
)
from dramaclip.engines.narration.prompt_rules import assemble as _assemble_rules
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.semantic.llm_client import (
    LlmClient,
    LlmResponseFormatError,
    LlmUnavailable,
    client_for,
)

logger = logging.getLogger(__name__)

COPY_LLM_TIMEOUT_S = 240.0  # 与编剧同量级：多槽位成稿实测可达 100s+
_ATTEMPTS = 2
# 端点停顿窗口常在分钟级（2026-10-06 真机：连续两波 >240s 的字节间停顿整条报废）：
# 网络类失败退避后再试，别背靠背撞同一堵墙。格式类失败（模型手滑）不退避。
_COPY_RETRY_BACKOFF_S = (15.0, 30.0)

#: JSON 解析失败的下一轮纠错指令。不回拼异常里的模型原文（可能是大段散文），
#: 只重申输出契约；与 flow_writer 的格式反馈同口径。
_FORMAT_RETRY_NOTE = (
    "\n\n【上一轮没有返回可解析的 JSON】本轮只输出一个 JSON 对象："
    '{"lines": [{"id": "槽位id", "text": "解说文案"}]}，'
    "不要解说正文、Markdown 代码围栏或任何解释；槽位 id 与数量严格按上面的清单。\n"
)


# 注册表/可编辑 UI 的缺省文本。运行时按模式组装见 _structure_prompt；
# 旧 _STRUCTURE_PROMPT 常量已移除，缺省见 _COPY_STRUCTURE_DEFAULT。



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
        "- {slot_contract}\n"
        # 编造禁令/条尾半句钩/「念着拗口」三簇已由基本功层（FUND_BASE
        # 纪律 + SLOT 手艺卡）逐字承担——同一指令在一份 system 里出现
        # 两三遍不提高遵从率，只摊薄其它规则的注意力（2026-11-04 审查 #8）。
        "【软约束（评分扣分）】\n"
        "- 篇幅由内容决定，不设字数上限：画面会按配音实测时长挑选并向前后扩窗，"
        "所以只管把这一幕讲透——不注水，也不为适配画面删事实；\n"
        "- {no_same_ending_adjacent}；\n"
        "- {core_motif_cap}\n"
        "【交稿前自检】\n"
        "- " + self_check + "\n"
        "- 每条念一遍，拗口、书面腔、总结腔的句子重写。\n"
        "- 每条是不是完整口播句？有没有四字标签、半截残句或只交事件摘要？\n"
        "- 有没有现场细节或人物反应？与相邻槽是否只是换序复述同一事实？\n"
        "- 收尾是否承接本段情绪，而不是固定 CTA 模板？"
    )


_COPY_STRUCTURE_DEFAULT = _structure_prompt("")  # 可编辑 UI 缺省；运行期复用带人设的好版本


def system_prompt(
    settings: dict[str, str], mode: str = "", *, partial: bool = False
) -> str:
    """真正发出去的 system：结构指令 + 与编剧共用的那一层基本功。

    基本功层必须在调用时拼：导入期拼死等于让「基本功」那张卡对填词不起作用。
    结构指令按模式组装，不设字数上限；篇幅最终由 TTS 实测时长与布局决定。
    ``partial``：局部重写只要求目标槽，不把全稿再生成一遍。
    """
    overrides = llm_prompts.overrides_from(settings)
    structure = overrides.get("prompt.copywriter_system") or _structure_prompt(
        mode, partial=partial
    )
    if overrides.get("prompt.copywriter_system") and partial:
        structure = (
            structure
            + "\n【本次只改局部】只输出标记「重写本槽」的槽位；其余槽位是上下文，"
            "不要出现在输出里。"
        )
    return structure + scriptwriter.fundamentals_layer(overrides, scope="slot", mode=mode)


#: 冲突字面：解说里「赌注/摊牌」几乎总落在这几个字上。只用来排序摘句，
#: 不参与审查评分（评分是 score_packet 的事，这里只解决「开场手里没料」）。
_CONFLICT_CHARS: tuple[str, ...] = (
    "钱", "死", "滚", "离婚", "凭什么", "你敢", "求", "救", "杀", "骗",
    "卖", "跪", "恨", "闭嘴", "散", "断", "穷", "赔", "抢", "赶",
)
_CONFLICT_MIN_LEN = 6
_CONFLICT_MAX_LEN = 26
_CONFLICT_TOP_K = 4


def _conflict_quotes(material: casting.MaterialByEpisode) -> list[str]:
    """全片字面冲突最高的几句原话，供开场槽取材。

    背景：开场槽只压住头几秒画面，它自己区间内的台词常常只是寒暄或背景交代，
    写开场时手里没有冲突素材，模型只能拿「还没…」「都以为…」撑住——抽检包里
    36 处「还没…」就是这么长出来的。这里把全片最狠的几句捞出来，作为**可引用
    的原话**给它，时间轴不动、取材区间不动。
    """
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for episode_id in material:
        for seg in casting.dialogue_of(material, episode_id):
            text = (seg.text or "").strip()
            if not (_CONFLICT_MIN_LEN <= len(text) <= _CONFLICT_MAX_LEN):
                continue
            if text in seen:
                continue
            hits = sum(1 for ch in _CONFLICT_CHARS if ch in text)
            if hits == 0:
                continue
            seen.add(text)
            scored.append((hits, text))
    scored.sort(key=lambda item: (-item[0], len(item[1])))
    return [text for _hits, text in scored[:_CONFLICT_TOP_K]]


def _slot_block(
    texts: list[NarrationText],
    segments: list[TimelineSegment],
    material: casting.MaterialByEpisode,
    target_ids: set[str] | None = None,
) -> str:
    """每个槽位一段：职责 + 它压在的画面区间 + **它那一集**区间内的台词与画面实据。

    ``target_ids`` 给定时只把这些槽标成「重写本槽」，其余槽给已有文案作上下文，
    模型只许改目标槽——复述缺口通常只落在一两句，全稿重写会顺手改坏本来通过的部分。

    第一个槽额外拿到「全片冲突最高的几句原话」：开场只看得见自己那几秒画面，
    不给它全片冲突素材，它只能靠占位句撑门面。
    """
    by_id = {segment.narration_id: segment for segment in segments if segment.narration_id}
    # 开场素材只算一次（跨集扫全片），不随槽位重复扫描
    opening_quotes = _conflict_quotes(material)
    lines: list[str] = []
    for slot_index, text in enumerate(texts):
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
        if target_ids is not None and not target:
            lines.append(
                f"[{text.id}] 角色：{text.role or '未标注'}｜已完成文案（上下文，不要重写）："
                f"{text.text}"
            )
            continue
        marker = "重写本槽｜" if target_ids is not None else ""
        head = (
            f"[{text.id}] {marker}角色：{text.role}｜要做的事：{text.brief}"
            if text.role
            else f"[{text.id}] 要做的事：{text.brief}"
        )
        lines.append(head + (f"｜本槽事实：{text.fact}" if text.fact else ""))
        if text.pace_note:
            # 时长左移（2026-12-23 体检 P1）：强结构槽位在写稿前拿到「可用画面最多
            # 约 X 秒（约 Y 字）」的软目标，避免写超后才在出片期被收短；只给参考，
            # 不改 2026-12-08「不限制字数、以内容讲清楚优先」的裁决。
            lines.append(
                f"  时长软参考（上限参考，不是字数指标；先把该讲的内容讲清楚，"
                f"不必为凑数注水）：{text.pace_note}"
            )
        lines.append(f"  取材：{label}，画面区间：{segment.start:.1f}-{segment.end:.1f}s")
        if slot_index == 0 and opening_quotes:
            lines.append(
                "  全片冲突最高的原话（开场取材用：需要点出赌注或摊牌时，可原样引用其中"
                "一句并加引号；它们属于别的集、别的时间，只借这句话，不许把事件搬到你这一槽）："
            )
            lines.extend(f"    「{quote}」" for quote in opening_quotes)
        if slot_index == 0:
            top_frames = _episode_top_frames_block(material, segment.episode_id)
            if top_frames:
                lines.append(
                    "  这一集最抓人的三帧（只作参照：判断这一集的气质、开场先给哪一帧；"
                    "写进本段的画面仍以本槽区间内的实据为准，不必逐帧描述）："
                )
                lines.extend(f"    {line}" for line in top_frames)
        inside = [
            seg for seg in pool if seg.start < segment.end and seg.end > segment.start
        ]
        if inside:
            # 声纹标签随行（多人对手戏引原话不张冠李戴）；无分离数据时照旧
            tagged = any(seg.speaker for seg in inside)
            lines.append(
                "  区间内台词（[角色X] 是声纹标签，只说明谁在说话；"
                "写文案用「剧里怎么喊人」里的词）：" if tagged else "  区间内台词："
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
            hint = _visual_slot_hint(frames)
            if hint:
                lines.append(hint)
        else:
            lines.append("    （该区间无画面轨：画面描写维持台词锚定，不得编造镜头细节）")
    return "\n".join(lines)


def _sanitize(
    raw: Any,
    texts: list[NarrationText],
    target_ids: set[str] | None = None,
    *,
    lenient_style: bool = False,
    style_notes: list[str] | None = None,
) -> dict[str, str]:
    """按 id 取用，绝不按位置推断；漏答、空答、元叙述、整句复读都算没答。

    篇幅不设硬闸：文案是否放得下由 TTS 实测时长与布局重排决定，不能在这里
    因为字数把整条方案判死。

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
        got[key] = value
    missing = [text.id for text in wanted.values() if text.id not in got]
    if missing:
        # 缺槽真拼不成片：任何轮次（含末轮）都拒，由调用方重试或失败。
        raise ValueError(f"编剧漏了 {len(missing)} 个槽位：{', '.join(missing)}")
    # 元叙述/整句复读是质量问题而非缺料：严格模式（前几轮）抛错触发带反馈重掷；
    # 末轮宽容模式只收集问题、不抛，让调用方带批注收下（T0-2）。
    style_issues = _metanarrative_issues(got) + _duplicate_issues(got)
    if style_issues and not lenient_style:
        raise ValueError(style_issues[0])
    if lenient_style and style_notes is not None:
        # 仅末轮宽容调用方传入收集器：把放行的软问题带回 trace 批注。
        style_notes.extend(style_issues)
    return got


def _duplicate_issues(filled: dict[str, str]) -> list[str]:
    """跨槽整句复读问题清单（剥标点后同句出现即报，按槽位顺序，首条与旧硬闸一致）。

    v0.2.5 7.2 实锤：mono「被看的，就是我」×2——第二处挤掉新信息位。
    延迟 import audit 与元叙述判定同款（模块加载期无环）。
    """
    from dramaclip.engines.narration.audit import _PUNCT_RE  # noqa: PLC0415

    issues: list[str] = []
    seen: dict[str, str] = {}
    for key, text in filled.items():
        normalized = _PUNCT_RE.sub("", text)
        if not normalized:
            continue
        if normalized in seen:
            issues.append(
                f"槽位 {key} 与槽位 {seen[normalized]} 整句复读：「{text[:24]}」——"
                "重复句保留首次出现，其余改写换角度（谁做了什么/数字怎么变）或删除"
            )
        else:
            seen[normalized] = key
    return issues


def _reject_duplicate_lines(filled: dict[str, str]) -> None:
    """整句复读严格闸：有问题即抛（旧调用方/单测沿用）。"""
    issues = _duplicate_issues(filled)
    if issues:
        raise ValueError(issues[0])


def _metanarrative_issues(filled: dict[str, str]) -> list[str]:
    """逐槽元叙述问题清单（镜头/画面/素材/转写类出戏表述）。

    prompt 零容忍，但离线 review_copy 只在网关/工具跑；生产填词链此前只验行长与
    id 覆盖——一句带「镜头/素材」的槽位文案会直接进 TTS。延迟 import 避免加载期环。
    """
    from dramaclip.engines.narration.audit import _METANARRATIVE_RE  # noqa: PLC0415

    issues: list[str] = []
    for key, text in filled.items():
        hit = _METANARRATIVE_RE.search(text)
        if hit:
            issues.append(
                f"槽位 {key} 出现元叙述「{hit.group(0)}」："
                "禁止提及镜头/画面/素材/转写（零容忍）"
            )
    return issues


def _reject_metanarrative(filled: dict[str, str]) -> None:
    """元叙述严格闸：有问题即抛（旧调用方/单测沿用）。"""
    issues = _metanarrative_issues(filled)
    if issues:
        raise ValueError(issues[0])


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
        f"人物表（优先沿用以下称呼并前后一致；原片无名或称呼难记时，可在解说里改用"
        f"观众易记的稳定代称，如「女主」「这个女人」，但必须与表中人物一一对应，"
        f"同一人全程不换名、不与其他人物混淆）：{'、'.join(spine.cast) or '未提供'}"
        + story_contract.asset_block(spine)
    )


def _cast_block(
    texts: list[NarrationText], segments: list[TimelineSegment], material: casting.MaterialByEpisode
) -> str:
    """本片取材集「剧里怎么喊人」：只给词，不给归属。

    转写里的说话人只有「角色A/B/C」（声纹聚类），填词模型手里没有合法称呼，只能
    自己编一个（审查器 COPY_SPEAKER_RESOLVE 抓的就是这个），或者干脆写「角色A」。
    台词里本来天天在喊人——「大哥：洗头不？」「老公，我们怎么办」——这些是剧里
    现成的叫法，抄给它比让它猜准。

    刻意不写「谁是大哥」：同一标签的台词里能冒出三个不同呼语（聚簇把别人的台词
    并了进来），按前缀指认说话人必错。归属由读台词的模型自己判断。
    """
    by_id = {segment.narration_id: segment for segment in segments if segment.narration_id}
    seen: dict[str, casting.EpisodeMaterial] = {}
    for text in texts:
        segment = by_id.get(text.id)
        if segment is None:
            continue
        entry = material.get(segment.episode_id)
        if entry is not None and entry.cast:
            seen.setdefault(segment.episode_id, entry)
    if not seen:
        return ""
    lines = ["\n\n【本片里剧里怎么喊人（台词里现成的叫法，写文案直接用这些词）】"]
    for entry in sorted(seen.values(), key=lambda item: item.number):
        lines.append(f"第{entry.number}集：{'、'.join(entry.cast)}")
    lines.append(
        "这些是剧里喊人的词，不是「谁是谁」——哪句话是谁说的，你按台词自己判断。"
        "表里没有的人就写「那人」「她」「对方」，不许另起名字。"
    )
    return "\n".join(lines)


#: 每集在概览里最多列三帧：只补「这一集拿得出什么」的视野，不是逐帧清单。
#: 给满 top8 会让 user 提示词涨 44%（实测 5283→7612 字），模型转成描述性长句。
_BOARD_TOP_K = 3


def _episode_top_frames_block(
    material: casting.MaterialByEpisode, episode_id: str
) -> list[str]:
    """某一集「最抓人的三帧」：只给开场槽看，用来判断这一集的气质与先给什么。

    为什么只给开场：后续槽位自带区间实据，再给全集只会让它们「把好画面都写一遍」，
    实测会把文案拖成逐帧描述（长句硬伤 2→6 条）。这与既有设计同一条纪律——
    全片冲突原话也只喂开场槽（``_conflict_quotes``），信息只给用得上的那个角色。

    把整集 top8 全倒进去同样是错的（user 提示词 +44%），所以压到三条，并写明
    「只作参照、写进某段仍以该段区间实据为准」。无帧返回空表。
    """
    entry = material.get(episode_id)
    if entry is None or not entry.frames:
        return []
    top = sorted(
        entry.frames, key=lambda frame: float(frame.get("watch_score") or 0), reverse=True
    )[:_BOARD_TOP_K]
    top.sort(key=lambda frame: float(frame.get("t") or 0.0))
    return [scriptwriter.format_frame_line(frame) for frame in top]


#: 竖屏里承载情绪的最小景别（调研口径）：特写/近景能落到脸与手，全景在手机屏上发空。
_CLOSE_SHOTS = ("特写", "近景")
_WIDE_SHOTS = ("全景", "远景")
#: 只在真有一帧够抓人时提示景别用法：5-6 分的过场帧没什么可写，提示只会占位。
_HINT_STRONG_SCORE = 7.0


def _visual_slot_hint(frames: list[dict[str, str]]) -> str:
    """按本槽画面实据给一句写法提示：景别适配竖屏 + 情绪走向。

    依据 2026-12-08 调研（抖音/快手短剧推广与二创解说的通行做法，见方案文档 4.7）：
    竖屏取景框只装得下一个人一张脸，情绪靠特写/近景承载；大景别在手机屏上信息弱。
    这条只影响「把这个槽写成什么画面细节」，不改剧情、不改长度。

    刻意不列举动作词（「眼神、泪、攥紧…」）——实测那样写模型会把两个动作塞进
    同一句，长句硬伤从 2 条涨到 5 条。只说「落到脸或手上」，让它自己选一个。

    只输出一句、措辞用「优先/若」，因为这些是素材实况不是硬规则；无帧返回空串，
    无画面轨集的提示词与之前逐字节一致。
    """
    if not frames:
        return ""
    shots = [str(frame.get("shot") or "").strip() for frame in frames]
    moods: list[str] = []
    for frame in frames:
        mood = str(frame.get("mood") or "").strip()
        if mood and mood not in moods:
            moods.append(mood)
    best = max(frames, key=lambda frame: float(frame.get("watch_score") or 0))
    best_shot = str(best.get("shot") or "").strip()
    hints: list[str] = []
    if float(best.get("watch_score") or 0) >= _HINT_STRONG_SCORE:
        if any(token in best_shot for token in _CLOSE_SHOTS):
            hints.append(
                f"本槽最抓人的一帧是{best_shot}：情绪落到脸或手上，别摊开写整间屋子"
            )
        elif shots and all(
            any(token in shot for token in _WIDE_SHOTS) for shot in shots if shot
        ):
            hints.append(
                "本槽素材以全景为主，竖屏里远景发空：写人在做什么、手里拿着什么，"
                "不要描写空间与场面"
            )
    if len(moods) >= 2:
        hints.append(
            f"本槽情绪从「{moods[0]}」走到「{moods[-1]}」：按这个变化写，不要一路同一个状态"
        )
    if not hints:
        return ""
    # 画面细节与「一口气念完」是两条会打架的约束（实测：给了画面实据，模型容易
    # 把一句话堆成两个动作），所以在同一处把断句纪律再钉一次，且给数字——
    # 只写「念得完」它照旧堆动作，写「15–25 字」才真的拆句。
    return (
        "  画面怎么写："
        + "；".join(hints)
        + "。一句只说一件事，每句 15–25 字，不要把两个动作塞进同一句。"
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
        + _cast_block(plan.narration_texts, plan.timeline, material)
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


def _closing_length_feedback(
    plan: PlanData,
    filled: dict[str, str],
    target_set: set[str] | None,
) -> str:
    """收尾句超长时生成一次定向重写反馈；其他 copy 规则不在填词循环里重试。"""
    from dramaclip.engines.narration.copy_audit import (  # noqa: PLC0415
        plan_copy_inputs,
        review_copy,
    )

    _, slots = plan_copy_inputs(plan)
    closing_id = slots[-1].get("id") if slots else None
    if target_set is not None and (closing_id is None or closing_id not in target_set):
        return ""

    current_text = {item.id: item.text for item in plan.narration_texts}
    current_text.update(filled)
    lines = [
        {"id": item.id, "text": current_text.get(item.id, "")}
        for item in plan.narration_texts
    ]
    report = review_copy(lines, slots, mode=plan.mode)
    hit = next(
        (
            finding
            for finding in report.findings
            if finding.rule_id == "COPY_SENTENCE_LENGTH" and not finding.passed
        ),
        None,
    )
    if hit is None:
        return ""
    return (
        "\n\n【收尾句过长，需要重写】"
        f"{hit.message}。{hit.fix_hint}。"
        "只修改收尾槽，保持剧情事实、槽位 id 与 JSON 结构不变。"
    )


def _attach_copy_defects(plan: PlanData) -> PlanData:
    """终稿逐槽审查快照（A1）：槽位覆盖/元叙述一次算清，随方案落库。

    算交给 copy_audit.review_plan_copy——那是文案体检的唯一出口，读侧（旧库补算）
    也走同一份，不许两处各长一套尺子。
    """
    from dramaclip.engines.narration.copy_audit import review_plan_copy  # noqa: PLC0415

    return plan.model_copy(update={"defects": review_plan_copy(plan)})


def _record_copy_attempt_error(
    exc: Exception,
    *,
    attempts: list[dict[str, Any]],
    round_index: int,
    user_prompt: str,
) -> str:
    """记录一轮写稿异常，并返回下一轮实际使用的 prompt。"""
    format_like = isinstance(
        exc,
        (LlmResponseFormatError, ValueError, TypeError, KeyError),
    )
    entry: dict[str, Any] = {
        "error": f"{type(exc).__name__}: {exc}",
        "error_kind": "format" if format_like else "service",
    }
    if isinstance(exc, LlmUnavailable):
        if exc.raw_head:
            entry["raw_head"] = exc.raw_head
        if exc.finish_reason:
            entry["finish_reason"] = exc.finish_reason
    attempts.append(entry)

    last_round = round_index == _ATTEMPTS - 1
    if not format_like and isinstance(exc, LlmUnavailable) and not last_round:
        delay = _COPY_RETRY_BACKOFF_S[min(round_index, len(_COPY_RETRY_BACKOFF_S) - 1)]
        logger.warning(
            "LLM 服务类失败，%.0fs 后重试 (%d/%d)", delay, round_index + 1, _ATTEMPTS
        )
        time.sleep(delay)
    elif format_like and not last_round:
        # 反馈注入（编剧链 _FORMAT_REINFORCEMENT 同款纪律）：原样重发同一
        # prompt 等于期待模型原样再犯。JSON 解析失败只重申契约（异常里带
        # 模型散文，不回拼）；_sanitize 硬闸违例则把具体原因喂回去。
        if isinstance(exc, LlmResponseFormatError):
            feedback = _FORMAT_RETRY_NOTE
        else:
            feedback = (
                f"\n\n【上一稿被判无效，原因】{exc}\n"
                "这一稿必须避开该问题：漏掉的槽位补齐、元叙述词（镜头/画面/素材类）"
                "换成故事内的表述、整句复读换角度；按原要求完整输出全部槽位。"
            )
        logger.info(
            "文案第 %d 轮结构化输出失败（%s），带反馈立即重问",
            round_index + 1,
            type(exc).__name__,
        )
        return user_prompt + feedback
    return user_prompt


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
        last_round = round_index == _ATTEMPTS - 1
        style_notes: list[str] = []
        try:
            set_prompt_key("prompt.copywriter_system")
            raw = llm.chat_json(system, round_prompt, temperature=0.75)
            # T0-2：末轮对元叙述/复读宽容（缺槽仍在 _sanitize 内 raise）；
            # 前几轮保持严格，让这两类问题走带反馈重掷。
            filled = _sanitize(
                raw,
                plan.narration_texts,
                target_set,
                lenient_style=last_round,
                style_notes=style_notes,
            )
        except (LlmUnavailable, ValueError, TypeError, KeyError) as exc:
            round_prompt = _record_copy_attempt_error(
                exc,
                attempts=attempts,
                round_index=round_index,
                user_prompt=user_prompt,
            )
            continue
        length_feedback = (
            _closing_length_feedback(plan, filled, target_set)
            if not last_round
            else ""
        )
        if length_feedback:
            attempts.append({
                "raw": raw,
                "retry": "closing_sentence_length",
                "feedback": length_feedback,
            })
            round_prompt = user_prompt + length_feedback
            continue

        accepted_entry: dict[str, Any] = {"raw": raw, "accepted": True}
        if style_notes:
            # 末轮带批注收下：元叙述终稿另由 _attach_copy_defects 落 COPY_NO_METANARRATIVE；
            # 整句复读暂无 copy_audit 规则，先在往返 trace 留痕。
            accepted_entry["accepted_with_notes"] = style_notes
        attempts.append(accepted_entry)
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


def _repair_closing(
    plan: PlanData, filled: dict[str, str], llm: LlmClient
) -> tuple[dict[str, str], dict[str, Any] | None]:
    """收尾缺「看全集」不再自动补写。

    2026-12-08 业主裁决：CTA 非必须——多数片子靠剧情、故事性与吸引力让人自己
    去点，收尾停在悬念上就成立。自动补一句「点击左下角看全集」会把好收尾改坏，
    故本兜底停用（函数与调用点保留，口径再变时不必重接线）。
    """
    del plan, llm
    return filled, None
