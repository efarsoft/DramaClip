"""整篇线提示词组装：system（按链分流）+ user（转写/选段表/风格块）。

**为什么单独成模块**：提示词是「教模型什么」，落位（flow_place）是「它写完放哪」，
闸链（flow_writer）是「写完怎么验」——三件事混在一个文件里时，行帽只能靠记账欠着。
本模块只组装文本，不调用 LLM、不认识闸。

两条链的契约不同：**按号链**（0.2.7 生产默认，有选段表）不写 quote、只给 no；
**引文链**（无候选表的旧链路）仍要求每句给 quote。旧实现把两套要求同时写进
system，而 user 消息又说「不要再靠 quote 对齐画面」——模型只能猜。
"""

from __future__ import annotations

import logging
from typing import Any

from dramaclip.engines.genre_taxonomy import genre_emphasis_block
from dramaclip.engines.narration import diversity
from dramaclip.engines.narration.candidates import Candidate
from dramaclip.engines.narration.pace import CHARS_PER_SECOND
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS
from dramaclip.engines.narration.script_evidence import script_context_suffix
from dramaclip.engines.narration.scriptwriter import (
    FUNDAMENTALS,
    format_mute_canvas,
    format_transcript_episodes,
    format_visual_tracks,
)

logger = logging.getLogger(__name__)

#: 共用底座自检里与**按号链**正面打架的一句。两条链共用 `FUNDAMENTALS`，但这条链上：
#: ① 模型根本不写时间码（时间由候选段真实起止 + 落位决定），教它检查「时间起止递增
#: 互不重叠」是让它核对一个自己没产出的字段；②「段数达到要求下限」与选段表的「不必
#: 填满：宁可少而准」直接冲突——同一份提示词里两句互相矛盾，模型只能猜。
_SHARED_TIME_SELF_CHECK = "- 每段时间起止真实递增、互不重叠，段数达到要求下限；\n"
_BY_NUMBER_SELF_CHECK = "- 句子数跟着故事走：讲透就多写两句，没得讲就少写，不凑数；\n"


def _flow_system(by_number: bool = False) -> str:
    """整篇线 system 提示词，按链分流。

    ``by_number=True`` 是选段表链路（0.2.7 生产默认）：画面落点由候选段决定，模型
    不写 quote。旧契约里「每句给 quote」的三处要求在这条链上自相矛盾——user 消息
    明说「不要再靠 quote 对齐画面」、填法只给 no——两套要求一起压着，模型只能猜，
    还把注意力花在用不上的字段上。引文链（无候选表）仍按原契约走。

    语速口径只留一个：``pace.CHAR_PER_SECOND``（3.4 字/秒）。旧提示词写「每秒约四个
    字」，门禁按 3.4 判超窗——模型照着教的话写，每一句都在被自己的门禁判超窗。
    """
    if by_number:
        task = (
            "本轮交付形态：**一篇连贯的解说文章**。画面落点由下方选段表决定：你只管"
            "「第几号、说什么」，不要算任何时间戳、不要管画面窗口。只管把故事讲得抓人。\n"
        )
        output = (
            '{"hook": {"text": "开场钩子句", "alt": {"text": "备选钩子，换种开场形态；'
            "无合适备选就省略\"} }, "
            '"segments": [{"no": 选段号, "text": "解说句", '
            '"highlight": true 可选, "emo": "语气档，可选" }…], '
            '"cta": {"text": "结尾引导句"}}。\n'
        )
        discipline = (
            "【用号纪律】\n"
            "每句的 no 来自下方选段表，是它落在哪段画面上的唯一凭据；纯转场/情绪句写 "
            "no: null（按上一句之后顺延）。**不要写 quote**：这条链不靠引文对齐，写了"
            "也不会被使用。text 是写给观众听的解说，不要照抄表里的台词——画面原声会"
            "呈现台词本身，你写的是承接与推进。\n"
            "**字数参考上限**：每段表里给了「≤N字」（含标点，按口播 "
            f"{CHARS_PER_SECOND:g} 字/秒折算）——那是参考上限不是硬闸：先把该讲的"
            "内容讲清楚，不必为凑字数注水，也不必为卡字数删事实；画面会按实测音频"
            "扩窗或借空隙。\n"
        )
        self_check = (
            "- 每句的 no 都在选段表里，且没有两句用同一个号；\n"
            "- 每句尽量控制在表里给的「≤N字」参考上限内（内容优先，讲清为主）；\n"
            "- 通读一遍：有没有一句是只为凑长度写的，删掉它。"
        )
    else:
        task = (
            "本轮交付形态：**一篇连贯的解说文章**，不是时间轴——不需要你算任何时间戳、"
            "不需要管画面窗口，画面落点由后置工序按你的台词引用自动对齐。只管把故事"
            "讲得抓人。\n"
        )
        output = (
            '{"hook": {"quote": "开场句依据的原文台词，一字不差摘录，无则空串", '
            '"text": "开场钩子句", "alt": {"quote": "…", "text": "备选钩子，换种开场形态；'
            "无合适备选就省略\"}, "
            '"segments": [{"quote": "该句依据的原文台词，无则空串", "text": "解说句", '
            '"highlight": true 可选, "emo": "语气档，可选" }…], '
            '"cta": {"quote": "…", "text": "结尾引导句"}}。\n'
        )
        discipline = (
            "【引用纪律】\n"
            "每个句子的 quote 从下方转写台词行里**一字不差**摘录（可以是该句"
            "台词的开头片段），后置工序按它把这句对齐到画面窗口；多数句子应当有锚，"
            "纯转场/情绪句可给空串；**同一句台词最多被一个句子引用**——两处引用同一段"
            "画面就是紧挨着复读。text 是写给观众听的解说，不要照抄 quote 的台词原文"
            "——被引用的台词由画面原声呈现，你写的是承接与推进。\n"
        )
        self_check = (
            "- 每句 quote 都能在转写里一字不差找到（或为空串）；\n"
            "- 同一句台词没有被两个句子引用；\n"
            "- 通读一遍：有没有一句是只为凑长度写的，删掉它。"
        )
    fundamentals = FUNDAMENTALS
    if by_number:
        if _SHARED_TIME_SELF_CHECK in fundamentals:
            fundamentals = fundamentals.replace(
                _SHARED_TIME_SELF_CHECK, _BY_NUMBER_SELF_CHECK
            )
        else:  # 底座改写后这句没了：只告警不抛，提示词漂移不该拦住出片
            logger.warning("共用底座自检句已改写，按号链的时间/段数自检未替换")
    return (
        "【身份与边界】\n"
        "你是这部剧的解说编剧。你看到的只有下面给出的台词转写（开头几集为整集全量，其余集是跨头尾的抽样，不是全集逐字）；集外的故事一概不知，也不要补。"
        "你要交付的是导看全集的推广片：讲完，观众要连夜去刷原剧。\n"
        "【任务】\n"
        + task
        + fundamentals
        + "\n【CTA】" + RULE_TEXTS["cta_three_part"] + "\n"
        + "\n【开场：四种形态里挑最贴这部题材的一种】\n"
        "无论选哪种，第一句都要同时立住「我站谁」（具体的人+处境/赌注）与"
        "「凭什么」（打破一个默认预期，让人冒出「接下来怎么办」的问题）——"
        "只有冲突事件没有预期差（纯打脸/耳光式开场）不算钩子，"
        "禁「他竟然…」式空钩。\n"
        "①结局前置：第一句就抛最震撼的结果或瞬间，不做任何铺垫（复仇/犯罪/反转题材顺手）；\n"
        "②反常识断言：一句颠覆常识的判断或反问，逼观众想反驳（人性/现实题材顺手）；\n"
        "③绝境点名：把窒息级的困境和具体处境叠进一句（灾难/求生/家庭题材顺手）；\n"
        "④诡异疑问：呈现一个说不通的场景，让人必须问为什么（悬疑/奇幻题材顺手）。\n"
        "首句控制在口播三秒念得完的长度。\n"
        "【输出】\n"
        "只输出 JSON，不要多余文字："
        + output
        + discipline
        + "【highlight 纪律】\n"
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
        "【交稿前自检】\n" + self_check
    )


#: 可编辑 UI 缺省：模块常量在导入期固定，登记表按名字取（见 llm_prompts.SPECS）。
#: 取按号链版本——0.2.7 生产默认走选段表，UI 上看到的必须是这条链真正用的契约。
FLOW_SYSTEM = _flow_system(by_number=True)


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
    by_number = bool(candidates)
    if by_number:
        # 按号链不写 quote：这段转写是给模型认剧情用的，别再要求它摘录
        anchor_block = (
            "转写按集分组（每组以「【第N集】」单独一行开头），其后每行一条台词，"
            "格式为「开始-结束 台词」，时间为该集内的相对时间。"
            "开头几集整集全量逐字，其余集受上下文预算限制为跨头尾的均匀摘录"
            "（集首与集尾台词必定保留），不是全集逐字——它是给你认剧情、找冲突用的，不是给你抄的。\n"
        )
    else:
        anchor_block = (
            "转写按集分组（每组以「【第N集】」单独一行开头），其后每行一条台词，"
            "格式为「开始-结束 台词」，时间为该集内的相对时间。"
            "开头几集整集全量逐字，其余集受上下文预算限制为跨头尾的均匀摘录"
            "（集首与集尾台词必定保留），不是全集逐字。你的 quote 必须从这些台词行里摘录。\n"
            f"句子长度参考节奏：按每秒约 {CHARS_PER_SECOND:g} 个字的口播速度折算，"
            "一句解说顺口的长度大约是它所锚定的那段台词的时长——关键冲突可以多给两句"
            "戏份，转场过渡一句带过即可；这是参考不是硬性上限，讲得自然优先。"
        )
    candidates_block = format_candidate_block(candidates or [])
    style_block = f"\n解说风格要求：{style_directives}" if style_directives != "" else ""
    trailing = script_context_suffix(
        episode_inputs, format_visual_tracks(episode_inputs), format_mute_canvas(episode_inputs)
    )
    user_prompt = (
        f"项目：{project_name}\n"
        f"句子数随剧情需要而定：把关键冲突讲透、反转给足戏份；故事短就少写几句。\n"
        f"{anchor_block}\n"
        f"{angle_block}\n"
        + (f"{candidates_block}\n" if candidates_block else "")
        + "台词转写：\n" + transcript_block
        + trailing
        + genre_emphasis_block(genre)
        + f"{style_block}"
    )
    override = (prompts or {}).get("prompt.flow_system")
    system = override if override else _flow_system(by_number=by_number)
    avoid_block = diversity.past_copy_block(past_copies or [])
    if avoid_block:
        user_prompt = f"{avoid_block}\n{user_prompt}"
    return system, user_prompt


def format_candidate_block(candidates: list[Candidate]) -> str:
    """选段表（喂 LLM）：一行一段，号/集/起止/长度/**字数上限**/冲突分/台词引子。

    为什么不给整篇时间轴：给时间码模型就会算时间码，而它算不准（旧链路「估算
    差半句」是同一件事的另一种表现）。给它一张**真实存在的段表**，它只需要做
    一件它擅长的事——决定讲哪几段、每段说什么。

    为什么每行给「≤N字」：0.2.7 实测稿里表只给时长，模型自己做除法——4.4s 的窗
    写了 28 字（门禁按 3.4 字/秒判超窗，模型按「每秒四个字」写）。除法在这里做完，
    口径与门禁同源（`pace.char_budget`），模型照着上限写就不会超窗。
    """
    if not candidates:
        return ""
    rows = [
        f"{item.number}. 第{item.episode_number}集 {item.start:.2f}-{item.end:.2f}s"
        f"（{item.duration_s:.1f}s，≤{item.max_chars}字，冲突 {item.score:.0f}）"
        + (f"「{item.quote}」" if item.quote else "（本段无台词，动作戏）")
        for item in candidates
    ]
    return (
        "【选段表·本轮按号选段】\n"
        "下面是编排层从素材里算出的**真实可铺段**，编号是唯一凭据。你只管选号、写字：\n"
        "不要算时间码，也不要再靠 quote 对齐画面。\n"
        + "\n".join(rows)
        + "\n填法：segments 每行写 {\"no\": 选段号, \"text\": \"解说句\", "
        "\"highlight\": true 可选, \"emo\": \"语气档，可选\"}；"
        "纯转场/情绪句写 {\"no\": null, \"text\": …}。\n"
        "- no 必须来自上表，不许自己编号；号错了这句会被退回重写；\n"
        "- **字数参考括号里的「≤N字」**（含标点）：那是参考上限不是硬闸，先把内容"
        "讲清楚；画面会按实测音频扩窗或借空隙；\n"
        "- 一段最多用一次（同一段被两句引用＝紧挨着复读）；\n"
        "- **不必填满**：故事需要几句就用几段，宁可少而准，不要为凑长度硬塞；\n"
        "- 顺序跟着上表走（集号、时间递增），别跳来跳去。"
    )



