"""B10 六维文案评分：一批方案一次 LLM 往返，产出排序信号 + 改进建议。

**软信号定位**：评分负责排序、改进建议和供质量门使用的维度数据；评分模块本身不写
defects，也不阻断规划。调用方最多把宽弱总分落成 L2 建议，硬门禁仍只由确定性质量规则
决定。评分失败/缺失时调用方降级为现状顺序（api/narration.py）。

六维对齐 DramaClip 转化质量线（JJYB-13 印证）：开头 3 秒钩子力与收尾导看力
是信息流转化的两端，权重并列最高；节奏/情绪/冲突是留人中段；画面潜力是
素材可看性兜底。每维 1-10，prompt 每档带**行为锚点**（具体可观察的描述，
禁抽象形容词）——LLM 打分方差大，锚点是把方差压下来的唯一手段。
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any

from dramaclip.engines import llm_prompts
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key, trace_path
from dramaclip.engines.semantic.llm_client import LlmUnavailable, client_for

_LOGGER = logging.getLogger(__name__)

SCORING_LLM_TIMEOUT_S = 240.0  # 与选题/成稿同量级：一次读整批方案的解说全文
_ATTEMPTS = 2

# 六维与权重：hook_power / cta_pull 并列最高（转化质量线的两端——开头留人、
# 收尾导看全集，正是 conversion.py 硬门禁盯的两个位置，软评分与其同轴）；
# conflict_clarity 次之（看不懂冲突则前四句全白给）；rhythm / emotion_curve
# 是留人中段；visual_potential 最低（画面主要由取材决定，文案只能间接影响它）。
WEIGHTS: dict[str, float] = {
    "hook_power": 0.25,
    "rhythm": 0.12,
    "emotion_curve": 0.12,
    "conflict_clarity": 0.16,
    "cta_pull": 0.25,
    "visual_potential": 0.10,
}
DIMENSIONS: tuple[str, ...] = tuple(WEIGHTS)

_SYSTEM_PROMPT = (
    "你是短剧剪辑成片的评审。下面按 [方案 N] 给出一组成片时间轴文本："
    "普通行是旁白/口播，【原声】是保留的角色对白；评的是观众实际看到、听到的短剧片段，"
    "不是纯旁白散文。为每一条方案按六个维度打 1-10 分，并给一句具体改进建议。\n"
    "打分必须按**行为锚点**对号入座，禁止凭印象给分：\n"
    "【hook_power 开头钩子力】判前 3 秒的声音和画面，旁白第一句或第一句【原声】冲突都算；"
    "判「代入点+预期差」，不判冲突画面强度："
    "代入点=观众立刻知道该代入谁（具体的人+具体的处境/赌注）；"
    "预期差=打破一个默认预期，让观众冒出必须知道答案的问题。"
    "9=第一句同时立住两者——3 秒内既知道「我站谁」又冒出「这怎么可能/接下来怎么办」"
    "（例：举着孕检单说「这婚我离定了」——人、立场、悬念同句成立）；"
    "7=预期差第一句就有，代入要读第二句才成立（或有代入但悬念靠第二句补出）；"
    "5=只有冲突事件没有预期差——打脸/下跪/耳光类强刺激开场，看得懂但不知道要追什么答案，"
    "或代入对象模糊（不知道该站谁）；3=开头讲人物身份或环境，五句内没有事件；"
    "1=开头与正片冲突无关（寒暄、概述、报幕腔）。\n"
    "【rhythm 节奏与信息密度】按完整成片判断，不要求旁白不停：高密度【原声】对白回合、"
    "动作转折和字幕信息都算信息推进。9=每个回合都推进新事实或新转折，无重复争执，"
    "口播句长适合两三秒切镜；7=多数段落推进剧情，至多一处可删重复；"
    "5=信息推进但夹带两三句空泛评论或同构争吵；3=大段复述同一件事、争吵原地打转或堆形容词；"
    "1=通篇没有新增信息。\n"
    "节奏里叠一层**机制重复**诊断（比逐字重复深一层，能引两处才判）："
    "①因果重复——每次推进都靠同一种巧合/对手自曝/陌生人送答案；"
    "②策略重复——每轮冲突都是同一种打法（质问→否认→提高音量），人物没有各自的筹码；"
    "③表达工整——每个转折都配同构微动作（攥拳/眼神一冷）或每段都以同构对仗收口；"
    "④信息密度均匀——每句携带的新信息量几乎相同，最重要的事件没拿到相应分量。"
    "豁免（不算重复）：有意的台词直开引用、人物口癖、首尾呼应但第二次有新含义"
    "——无法确认重复造成损失时不扣分。\n"
    "【emotion_curve 情绪起伏】9=文案里有明确的压抑→爆发拐点，且拐点落在具体动作句上；"
    "7=有强弱对比但拐点略平；5=情绪单一强度贯穿；3=情绪与事件脱节（事件平淡文案喊激烈）；"
    "1=通篇平铺直叙无强弱变化。\n"
    "【conflict_clarity 冲突可懂度】9=只看所选片段（旁白+【原声】）就能说清谁和谁、"
    "为什么、赌注是什么；7=关系清楚，赌注只需一句脑补；5=看得出有冲突但人物关系要靠猜；"
    "3=只有情绪词没有具体对立；1=读完不知道冲突是什么。\n"
    "【cta_pull 收尾导看力】看最后一个旁白或【原声】落点。9=收尾把「完整版更狠」落在"
    "具体悬念上"
    "（点名未揭的反转/未出的结果），或收一句名场面共鸣/转发语（替观众说出心里话，"
    "让人想转发给同好），让人必须点进去；7=收尾指向看全集但悬念笼统；"
    "5=收尾有导看意图却夹带剧情总结，冲劲被摊薄；3=收尾是文案自然结束，无导看动作；"
    "1=收尾出现「关注我」「点赞」类平台违禁腔或与正片无关的话。\n"
    "【visual_potential 画面潜力】9=文案句句对应可拍画面（动作、对峙、场景可想象）；"
    "7=多数句子有画面，个别内心独白难拍；5=一半句子是抽象评论没有对应画面；"
    "3=文案主要靠旁白解释画面之外的信息；1=完全无法想象对应画面。\n"
    "改进建议（suggestion）必须具体到「改哪一句、怎么改、保留什么」，用中文，"
    "例如「开头 5 秒才入题，把身份反差提到第一句；冲突骨架保留不动」；"
    "修订不是换同义词——诊断出机制重复时给新的推进方式，不是换措辞；"
    "禁止「建议优化文案」这类空话，禁用「高级/更精彩/更有张力」类形容词堆叠"
    "（叠形容词不改变任何可执行事实）。"
    "对白/对谈模式不要因为存在大段原声对白（【原声】行）而扣分；只有当原声回合重复、断句残缺或"
    "没有推进冲突时才在节奏/冲突维度扣分。"
    "每条方案都要给建议，好方案也给（指出还能更狠的一处）。\n"
    "【好结构对照（各维档位仍以上面锚点为准；这些形态来自高赞切片与投流爆量的实测拆解，"
    "出现了就按对应维度给高分，别误判成平庸）】\n"
    "开场：· 高光/结果前置：最有冲击力的瞬间或结果放在第一行，只展示结果删掉到达它的过程，"
    "让人冒出「为什么/怎么回事」；\n"
    "· 动作开场：第一句是一个正在发生的动作（某人+动作+反常结果），"
    "不是「某人+身份+事件名」的摘要；\n"
    "· 一句一个动作：短句带动作，平均十二到十八字；\n"
    "中段：· 憋屈拉满再翻转：痛点场景连续叠加压到临界再翻盘，落差越大越留人；\n"
    "· 反差对撞：同一人或同一场戏里的强烈反差（极惨 vs 极强/极贵）压进同一句或相邻两句；\n"
    "· 对比复现递进：同一场景出现两次以上、每次待遇或态度升级，用重复做情绪绑定；\n"
    "· 转折后跟事实：可/直到/没想到后面紧跟具体事实，不空喊；\n"
    "· 透过程不透结果：反转的发生可以摊开，谜底与结局留一手；\n"
    "收尾：· 抱一个具体问题：结尾留一个能引发评论或追看的真实悬念点（谁做的/为什么/后来呢）；\n"
    "· 收尾停在半拍上（话未说完、事未落定）。\n"
    "通用：· 主角多用代称（男孩/女人/妹妹/老板）少用真名。\n"
    '只输出 JSON：{"scores": [{"index": 方案编号整数, '
    '"dims": {"hook_power": 分数, "rhythm": 分数, "emotion_curve": 分数, '
    '"conflict_clarity": 分数, "cta_pull": 分数, "visual_potential": 分数}, '
    '"suggestion": "一句具体改进建议"}]}，不要其他文字。'
)


def weighted_total(dims: dict[str, float]) -> float:
    """六维加权和（1-10 同尺度）；缺维按在场权重归一，不假装缺失维度满分。"""
    present = {dim: value for dim, value in dims.items() if dim in WEIGHTS}
    if not present:
        raise ValueError("没有任何合法维度，无法计算总分")
    mass = sum(WEIGHTS[dim] for dim in present)
    return round(sum(WEIGHTS[dim] * value for dim, value in present.items()) / mass, 2)


def _parse_dims(raw: Any) -> dict[str, float]:
    """钳 1-10、丢非数值、丢未知维度；全丢光则回空 dict（调用方整条丢弃）。"""
    if not isinstance(raw, dict):
        return {}
    dims: dict[str, float] = {}
    for dim in DIMENSIONS:
        value = raw.get(dim)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue  # 非数值（含 bool：True 是 int 子类，必须显式排除）
        dims[dim] = float(min(10, max(1, value)))
    return dims


def _parse_batch(raw: Any, expected: int) -> dict[int, dict[str, Any]]:
    """按 index 归位一批评分；越界 index 与零合法维度的条目整条丢弃。"""
    items = raw.get("scores") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError("评分未返回 scores 数组")
    parsed: dict[int, dict[str, Any]] = {}
    duplicates: list[int] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or not 1 <= index <= expected:
            continue
        dims = _parse_dims(item.get("dims"))
        if not dims:
            continue
        suggestion = item.get("suggestion")
        if index in parsed:
            # 重复编号＝LLM 手滑（同一变体评了两份）：后到者丢弃——分数张冠李戴比
            # 缺一份分更糟，且丢弃留痕让 attempts 能对账「为什么少了一条」。
            duplicates.append(index)
            continue
        parsed[index] = {
            "dims": dims,
            "total": weighted_total(dims),
            "suggestion": str(suggestion).strip() if isinstance(suggestion, str) else "",
        }
    if duplicates:
        _LOGGER.warning("评分批重复编号（后到者丢弃）：%s", duplicates)
    if not parsed:
        raise ValueError("评分未产出任何合法条目")
    return parsed


def format_variant(index: int, row: dict[str, Any]) -> str:
    """按成片时间轴组织评分输入：旁白与保留的原声对白都不能缺。"""
    raw_plan = row.get("plan_data")
    plan: dict[str, Any] = raw_plan if isinstance(raw_plan, dict) else {}
    narration_by_id = {
        str(item.get("id")): str(item.get("text", "")).strip()
        for item in plan.get("narration_texts", [])
        if isinstance(item, dict)
        and item.get("id") is not None
        and str(item.get("text", "")).strip()
    }

    lines: list[str] = []
    for segment in plan.get("timeline", []):
        if not isinstance(segment, dict):
            continue
        audio = str(segment.get("audio") or "")
        narration_id = segment.get("narration_id")
        narration = narration_by_id.get(str(narration_id), "") if narration_id else ""
        subtitle = str(segment.get("subtitle_text") or "").strip()

        if audio in {"narration", "ducked"} and narration:
            # ducked 段的字幕是被压低的原声床；评分只看观众主听到的旁白，避免同句重复。
            lines.append(narration)
        elif audio == "original" and subtitle:
            lines.append(f"【原声】{subtitle}")
        elif narration:
            lines.append(narration)
        elif subtitle:
            lines.append(f"【原声】{subtitle}")

    if not lines:
        # 旧数据/异常时间轴的兜底：至少把已有文案或字幕交给评分器。
        lines = list(narration_by_id.values()) or [
            f"【原声】{str(segment.get('subtitle_text', '')).strip()}"
            for segment in plan.get("timeline", [])
            if isinstance(segment, dict) and str(segment.get("subtitle_text") or "").strip()
        ]

    body = "\n".join(lines) if lines else "（无旁白或字幕文本，按时间轴结构与角度评估）"
    angle = str(row.get("angle") or "").strip()
    mode = str(row.get("narration_mode") or plan.get("mode") or "").strip()
    head = f"[方案 {index}]"
    if mode:
        head += f" 模式：{mode}"
    if angle:
        head += f" 角度：{angle}"
    return f"{head}\n{body}"


def score_variants(
    rows: list[dict[str, Any]],
    settings: dict[str, str],
    *,
    trace_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """一次 LLM 往返评一批方案；返回 {plan_id: {dims, total, suggestion}}。

    未配置抛 LlmUnavailable，产出全废抛 ValueError——两者都由调用方（api 层）
    catch 住降级，本模块不吞异常：留痕里 attempts 全是 error 就是失败的证据。
    """
    if not rows:
        return {}
    # 批内按 plan id 的确定性哈希乱序送评——同一方案不再永远占同一个
    # 位置（LLM 有首尾偏差）；评完按同一顺序映射回 plan_id，返回与输入顺序无关。
    order = sorted(
        rows,
        key=lambda row: hashlib.sha256(str(row.get("id", "")).encode("utf-8")).hexdigest(),
    )
    user_prompt = "\n\n".join(
        format_variant(index, row) for index, row in enumerate(order, start=1)
    )
    client = client_for(
        settings, min_timeout_s=SCORING_LLM_TIMEOUT_S, site="文案评分"
    )
    system = (
        llm_prompts.system_override(settings, "prompt.variant_scoring_system")
        or _SYSTEM_PROMPT
    )
    attempts: list[dict[str, Any]] = []
    scored: dict[int, dict[str, Any]] | None = None
    for _ in range(_ATTEMPTS):
        try:
            set_prompt_key("prompt.variant_scoring_system")
            raw = client.chat_json(system, user_prompt)
            scored = _parse_batch(raw, expected=len(rows))
        except (LlmUnavailable, ValueError, TypeError, KeyError) as exc:
            attempts.append({"error": f"{type(exc).__name__}: {exc}"})
            continue
        attempts.append({"raw": raw, "accepted": len(scored)})
        break
    stamp = time.strftime("%m%d_%H%M%S")
    dump_trace(
        trace_path(trace_dir, f"llm_variant_scoring_{stamp}.json"),
        {
            "engine": "variant_scoring",
            "system": system,
            "user": user_prompt,
            "attempts": attempts,
            "accepted": None if scored is None else len(scored),
        },
    )
    if scored is None:
        detail = "；".join(str(item["error"]) for item in attempts)
        raise ValueError(f"文案评分未产出可用结果：{detail}")
    return {str(order[index - 1]["id"]): entry for index, entry in scored.items()}


def score_one(
    plan_data: dict[str, Any],
    angle: str,
    settings: dict[str, str],
    *,
    trace_dir: Path | None = None,
) -> dict[str, Any] | None:
    """单稿评分（重写循环用）：返回 {dims, total, suggestion}；失败 None 不挡重写。

    成稿时方案尚未落库，拿不到行 id——构造单元素 rows 走同一条批路径
    （format/解析/system 全复用），假 id 只做返回键。
    """
    row = {"id": "rewrite", "angle": angle, "plan_data": plan_data}
    try:
        scored = score_variants([row], settings, trace_dir=trace_dir)
    except Exception:  # noqa: BLE001 - 诊断是增益不是依赖：失败只缺建议，复述卡点仍在
        return None
    return scored.get("rewrite")


def rank_variants(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """软排序（纯函数）：有分在前按 total 降序，平局按 variant_index 升序确定性兜底。

    **无分保持现状**：一行分数都没有时原样返回入参（同序同对象）——list_plans
    的逐字节降级就靠这条；部分有分时，无分行沉底但相对原序不动（评分缺失
    不该让老方案互相换位置）。稳定排序用 sorted 的稳定性，不引入随机。
    """
    if not any(row.get("score_total") is not None for row in rows):
        return rows
    scored = [row for row in rows if row.get("score_total") is not None]
    unscored = [row for row in rows if row.get("score_total") is None]
    scored.sort(key=lambda row: (-float(row["score_total"]), int(row.get("variant_index") or 0)))
    return scored + unscored
