"""角度选题：一个模式一次 LLM 调用，产出 K 条**卖点互异**的取材角度。
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from dramaclip.engines import llm_prompts
from dramaclip.engines.analysis import hotwords as cast_terms
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key, trace_path
from dramaclip.engines.narration import (
    angle_evidence,
    scriptwriter,
    story_arc,
    story_contract,
)
from dramaclip.engines.narration import (
    angle_grounding as grounding,
)
from dramaclip.engines.narration import (
    increment as increment_mod,
)
from dramaclip.engines.narration import (
    promo_task as promo_task_rules,
)
from dramaclip.engines.narration.angle_profiles import episode_profiles_block
from dramaclip.engines.narration.models import StoryBeat, Storyline, StorySpine
from dramaclip.engines.semantic.llm_client import (
    LlmContextOverflow,
    LlmUnavailable,
    client_for,
)

ANGLE_LLM_TIMEOUT_S = 240.0  # 与成稿同量级：要读完整剧摘录再给 K 条角度
# 单轮角度输出的 token 预算：实测本机网关接受 32K（8K 也接受），官方允许
# 到 384K。原来卡 8192 会被 reasoning 吃空 → finish_reason=length。
ANGLE_MAX_TOKENS = 32768
# 选题是结构化短输出，不需要思考。实测 thinking 关掉后 reasoning 0 token、
# 正文直达；开着 high 时 reasoning 能占 9k+ token，把预算吃光、正文 0 字。
ANGLE_THINKING_OFF = True
_ATTEMPTS = 2
_COMPACT_TOTAL_CAP = 160
_COMPACT_EPISODE_CAP = 24
_COMPACT_MAX_TOKENS = 8192
_MAX_NAME_CHARS = 12
_MAX_REASON_CHARS = 60
_MAX_HOOK_CHARS = 40
_MAX_SPINE_CHARS = 120
_MAX_RELATION_CHARS = 40
_MAX_PROP_NAME_CHARS = 30
_SPINE_REQUIRED = ("protagonist", "goal", "counterpart", "cliffhanger")
_PUNCT_RE = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")

# —— 选题引文（spine.evidence / 故事线拍点）接地严格度 ——
# 2026-12-23 业主裁决：默认不能太严——短剧解说允许合理演绎，别让一句引文对不上
# 就把整条角度/整批规划判死。
# strict：逐句核对；相似度 0.88、至少 2 句，对不上重掷直至失败（防硬编造用）。
# loose（默认）：相似度 0.72、至少 1 句即放行；对不上的单句移出证据并留提示，
#   不再判死整条角度；容忍 ASR 同音/虚词差异与合理改写。
# warn：不阻断，接不上的引文移出证据并在方案卡标「证据待核」。
EVIDENCE_STRICT = "strict"
EVIDENCE_LOOSE = "loose"
EVIDENCE_WARN = "warn"
_DEFAULT_EVIDENCE_MODE = EVIDENCE_LOOSE
_EVIDENCE_MODES = (EVIDENCE_STRICT, EVIDENCE_LOOSE, EVIDENCE_WARN)
_DEFAULT_EVIDENCE_THRESHOLD = 0.88
_LOOSE_EVIDENCE_THRESHOLD = 0.72
_DEFAULT_EVIDENCE_MIN_QUOTES = 2
_LOOSE_EVIDENCE_MIN_QUOTES = 1
_EVIDENCE_THRESHOLD_BOUNDS = (0.5, 0.95)
_EVIDENCE_MIN_QUOTES_BOUNDS = (1, 4)


@dataclass(frozen=True)
class EvidencePolicy:
    """一次选题运行的证据接地口径（全局/项目设置 + 规划单次覆盖解析而来）。"""

    mode: str = _DEFAULT_EVIDENCE_MODE
    # 显式传值优先；None 时按 mode 补档位内置默认（loose 0.72/1，strict 0.88/2）。
    threshold: float = field(default=None)  # type: ignore[assignment]
    min_quotes: int = field(default=None)  # type: ignore[assignment]

    def __post_init__(self) -> None:
        mode = self.mode if self.mode in _EVIDENCE_MODES else _DEFAULT_EVIDENCE_MODE
        object.__setattr__(self, "mode", mode)
        if self.threshold is None:
            default_threshold = (
                _LOOSE_EVIDENCE_THRESHOLD
                if mode == EVIDENCE_LOOSE
                else _DEFAULT_EVIDENCE_THRESHOLD
            )
            object.__setattr__(self, "threshold", default_threshold)
        if self.min_quotes is None:
            default_quotes = (
                _LOOSE_EVIDENCE_MIN_QUOTES
                if mode == EVIDENCE_LOOSE
                else _DEFAULT_EVIDENCE_MIN_QUOTES
            )
            object.__setattr__(self, "min_quotes", default_quotes)

    @property
    def enforce(self) -> bool:
        """只有 strict 档对引文对不上判死；loose/warn 移出问题引文并留提示。"""
        return self.mode == EVIDENCE_STRICT


def _optional_float(raw: Any) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _optional_int(raw: Any) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def evidence_policy(settings: dict[str, str] | None) -> EvidencePolicy:
    """从设置解析证据档位；空值/越界/脏值一律回退到当前档位的内置默认。

    默认 loose（宽松）：短剧解说允许合理演绎，一句引文对不上不该判死整条角度。
    阈值与最少句数是高级自定义项：留空跟随档位（loose 0.72 / 1 句，strict 0.88 / 2 句），
    显式给出但越界或无法解析时也回退，绝不让一个坏设置把选题链打挂。
    """
    settings = settings or {}
    mode = str(settings.get("narration.evidence_mode") or _DEFAULT_EVIDENCE_MODE).strip().lower()
    if mode not in _EVIDENCE_MODES:
        mode = _DEFAULT_EVIDENCE_MODE
    threshold_default = (
        _LOOSE_EVIDENCE_THRESHOLD if mode == EVIDENCE_LOOSE else _DEFAULT_EVIDENCE_THRESHOLD
    )
    threshold = threshold_default
    custom_threshold = _optional_float(settings.get("narration.evidence_match_threshold"))
    if custom_threshold is not None:
        low, high = _EVIDENCE_THRESHOLD_BOUNDS
        if low <= custom_threshold <= high:
            threshold = custom_threshold
    min_quotes = (
        _LOOSE_EVIDENCE_MIN_QUOTES if mode == EVIDENCE_LOOSE else _DEFAULT_EVIDENCE_MIN_QUOTES
    )
    custom_quotes = _optional_int(settings.get("narration.evidence_min_quotes"))
    if custom_quotes is not None:
        low, high = _EVIDENCE_MIN_QUOTES_BOUNDS
        if low <= custom_quotes <= high:
            min_quotes = custom_quotes
    return EvidencePolicy(mode=mode, threshold=threshold, min_quotes=min_quotes)


#: 规划面板单次覆盖的短字段 → settings 全键。
_EVIDENCE_OVERRIDE_FIELDS: dict[str, str] = {
    "mode": "narration.evidence_mode",
    "threshold": "narration.evidence_match_threshold",
    "min_quotes": "narration.evidence_min_quotes",
}


def normalize_evidence_override(raw: Any) -> dict[str, str]:
    """规划「本次证据口径」入参校验，返回可直接并入 settings 的全键 dict。

    与全局设置共用同一套值域；threshold/min_quotes 传空串或 None 表示清除自定义、
    回到所选档位默认。只收这三个字段——不借覆盖通道注入任意 settings 键。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("证据覆盖参数必须是对象")
    out: dict[str, str] = {}
    if raw.get("mode") not in (None, ""):
        mode = str(raw["mode"]).strip().lower()
        if mode not in _EVIDENCE_MODES:
            raise ValueError(f"证据档位非法：{mode!r}（应为 strict/loose/warn）")
        out[_EVIDENCE_OVERRIDE_FIELDS["mode"]] = mode
    if "threshold" in raw:
        value = raw["threshold"]
        if value is None or str(value).strip() == "":
            out[_EVIDENCE_OVERRIDE_FIELDS["threshold"]] = ""
        else:
            parsed_threshold = _optional_float(value)
            low, high = _EVIDENCE_THRESHOLD_BOUNDS
            if parsed_threshold is None or not (low <= parsed_threshold <= high):
                raise ValueError(f"相似度阈值需在 {low}~{high} 之间，实得 {value!r}")
            out[_EVIDENCE_OVERRIDE_FIELDS["threshold"]] = f"{parsed_threshold:g}"
    if "min_quotes" in raw:
        value = raw["min_quotes"]
        if value is None or str(value).strip() == "":
            out[_EVIDENCE_OVERRIDE_FIELDS["min_quotes"]] = ""
        else:
            parsed_quotes = _optional_int(value)
            low, high = _EVIDENCE_MIN_QUOTES_BOUNDS
            if parsed_quotes is None or not (low <= parsed_quotes <= high):
                raise ValueError(f"最少证据句数需在 {low}~{high} 之间，实得 {value!r}")
            out[_EVIDENCE_OVERRIDE_FIELDS["min_quotes"]] = str(parsed_quotes)
    return out


_SYSTEM_PROMPT = (
    "【身份】\n"
    "你是短剧切片分销的选题操盘手：判断这部剧能切出哪几条互不相同的片。\n"
    "【任务】\n"
    "下面给出一部剧的跨集台词转写与一个出片模式，为这个模式选出若干条**卖点互异**的"
    "取材角度：每条切进这部剧的不同一条线（不同的人物关系、不同的反转、不同的爽点类型），"
    "而不是把同一段剧情换个说法。每条角度都要能撑起一条「看完还想点全集」的推广片，"
    "禁止只够十五秒空钩的碎切片。\n"
    "【叙事母题】\n"
    "每条角度还要指定一条叙事母题（arc 字段）——这段故事按哪种骨架讲：\n"
    f"{story_arc.menu_line()}。\n"
    "母题按角度最吃哪个引擎来挑（人物反差选先扬后揭、憋屈蓄力选蓄力爆发、"
    "死局解谜选层层揭皮…），同一批角度的母题尽量不重复。\n"
    "【输出】\n"
    '只输出 JSON：{"angles": [{"name": "角度名", "reason": "为什么这条角度值得单出一条片",'
    ' "hook": "这条片的开场钩子首句", "arc": "母题id", "episode_numbers": [集号整数],'
    ' "protagonist": "主角名字+身份+和谁什么关系",'
    ' "goal": "这一条里他具体要办成/保住什么", "counterpart": "谁挡他+两人关系",'
    ' "transaction": "谁给谁什么/多少/条件；没有就写没有",'
    ' "turn": "哪一刻身份或选择翻了", "cliffhanger": "结尾卡在哪个未决动作",'
    ' "cast": ["这条片里出场的人物名字或稳定称呼，至少 2 个"],'
    ' "evidence": ["从转写一字不差摘录的 2 句支撑台词"],'
    ' "relationships": [{"source": "关系一端（cast 里的名字）",'
    ' "target": "关系另一端（cast 里的名字）",'
    ' "relation": "夫妻/父女/上下级/债主与欠债人这类具体关系",'
    ' "debt": "谁欠谁什么/谁拿住谁什么把柄；没有就写没有",'
    ' "status": "表面和睦/已经破裂/当众翻脸这类此刻状态"}],'
    ' "evidence_props": [{"prop_id": "这条片内唯一的短标识",'
    ' "name": "转写里出现过的物证/文件/金额/信物名",'
    ' "owner": "此刻在谁手里", "target": "这件东西指向/压住谁；没有就写无",'
    ' "first_seen": "第几集、什么场合第一次出现",'
    ' "payoff": "第几集、什么场合最后兑现；没兑现写未兑现",'
    ' "status": "埋下/被抢/亮出/被调包/已兑现"}]}]}，不要其他文字。\n'
    "上面 protagonist 到 cliffhanger、以及 cast/evidence/relationships/"
    "evidence_props，都是「每条角度」的直接字段：角度对象里没有 spine 这一层。"
    "要几条角度就写几个角度对象，对象之间用英文逗号隔开，每个对象自己一对 {} 收尾。\n"
    "【硬约束（解析器会校验）】\n"
    f"- 角度名互不相同，各不超过 {_MAX_NAME_CHARS} 字；\n"
    f"- reason 尽量不超过 {_MAX_REASON_CHARS} 字、hook 不超过 {_MAX_HOOK_CHARS} 字"
    "（超了会截断，不会因此弃用这条角度——先把话说清）；\n"
    "- arc 必须是上面列出的母题 id 之一；\n"
    "- spine 六项都不得为空；transaction/turn 确无内容写「没有」；cast 至少 2 个，"
    "每个名字/称呼必须来自三处之一：给定转写里出现过的名字、提示里列出的本剧字幕称呼、"
    "或标准亲属/职业称谓（岳母、婆婆、老板…）以及「X的妈」这类指代（X 须在转写里）；"
    "「寡妇」「那个女人」「角色A」这类没有出处的代称一律不收；evidence 至少 2 句，"
    "必须能在给定转写里找到——优先逐字摘录，轻微 ASR/同音字差异会被回填到原句，"
    "换事件或编造仍会直接重掷；\n"
    "- relationships 至少 1 条，source/target 必须是 cast 里的人，relation 不得为空；\n"
    "- evidence_props 至少 1 件，prop_id 在本条角度内唯一，owner/first_seen/status"
    "不得为空；name 优先用转写里出现过的物证名（拍得到的东西），换个说法但确实是"
    "剧里的实物也可以——出处对不上只会留一条提示，不会弃用这条角度。\n"
    "【选题质量（决定这条片成不成立）】\n"
    "- hook 须落在具体冲突事实：冲突/身份反差/秘密/误会/期限/揭示/生死/数字，禁空钩；"
    "hook 的下笔角度要符合所选母题的开场（先扬后揭的钩子抛风光、蓄力爆发的钩子抛当众羞辱、"
    "爆点回环的钩子抛最炸一瞬）；\n"
    "- 每个角度必须绑定具体的人物关系与一个明确的反转/爽点事件，禁止「逆袭人生」这类空泛概括；\n"
    "- 关系要写「谁欠谁、谁压谁、谁有资格说这句话」，不要只写「认识/同事」；"
    "关系账必须服务这条角度的冲突，不为凑数另开一条无关支线；\n"
    "- 证据道具优先选能反复出现、能被抢/被调包/当众亮出的东西；"
    "「误会」「感情」「面子」这类拍不出来的抽象词不算道具；"
    "道具必须服务同一个冲突，不能一件道具配一条无关支线；\n"
    "- 主角必须是主动方：spine.goal 写他这一条里主动要做成/保住的事；"
    "如果整条只有别人逼他、他全程没有选择或反击，这条角度不成立，换线；\n"
    "- 各条角度的取材集尽量不重叠——共用素材越多，两条片就越像同一部片；\n"
    "- 优先挖掘跨集因果链（前集埋线→后集爆发），单集内讲不完的爽点最值得单出一条片；\n"
    "- 取材集应够把冲突链讲完，不要只给开场两集；\n"
    "- 取材集必须覆盖所选母题骨架的关键拍：先扬后揭要含巅峰一幕与辛酸事件所在的集、"
    "逼近死线要含死线成立与压哨一幕所在的集、爆点回环要含最炸一幕所在的集、"
    "层层揭皮要含每层翻面所在的集——母题的开场拍与结尾拍都要有集可锚，锚不到的骨架等于没给；\n"
    "- 角度、理由与钩子只能来自给定转写，禁止编造转写之外的事件。\n"
    "【交稿前自检】\n"
    "- 任取两条角度，能不能一句话说出它们的区别？说不出就是在换说法，换线重选；\n"
    "- 每条 hook 里有没有一个具体的身份、数字或事件？"
)

# 零文案模式（raw_clip）专用：没有旁白槽位，母题/钩子/
# 句式规则无处落地——选题只干一件不可替代的事：挑跨集冲突链并命名（2026-10-20，
# 业主否掉单集锚定：吸引力在跨集因果链）。提示词不付母题菜单与文案约束的成本。
# 2026-12-23 升级：光选集号剪出来全是同一部片——每条方案必须交出一条**可执行
# 故事线**（拍点/爆点/结尾各一句台词，逐句对转写接地），剪辑期按线选窗。
_REEL_SYSTEM_PROMPT = (
    "【身份】\n"
    "你是短剧切片分销的选题操盘手：判断这部剧能切出哪几条互不相同的跨集故事线。\n"
    "【任务】\n"
    "下面给出一部剧的跨集台词转写、每集冲突档案与一个零解说出片模式，"
    "为它选出若干条**卖点互异**的取材方案：每条绑定一条完整故事线（前集埋线→后集爆发的因果链），"
    "并写清这条线从哪句起、爆在哪句、停在哪句，而不是把同一段剧情换个说法。\n"
    "【输出】\n"
    '只输出 JSON：{"angles": [{"name": "方案名", "reason": "为什么值得单出一条片",'
    ' "episode_numbers": [集号整数],'
    ' "beats": [{"episode": 集号整数, "quote": "该集台词原文一句"}],'
    ' "climax": {"episode": 集号整数, "quote": "最强冲突那句原文"},'
    ' "ending": {"episode": 集号整数, "quote": "这条线停在那句原文"}}]}，不要其他文字。\n'
    "【硬约束（解析器会校验）】\n"
    "- 方案名互不相同，各不超过 12 字；reason 不超过 60 字。\n"
    "- beats 至少 2 个（按集号从埋线到升级排列）、climax、ending 都是必填；"
    "每条的 episode 必须落在本条 episode_numbers 里。\n"
    "- 所有 quote 必须**逐字摘抄**对应集转写里的原句：不改写、不概括、不加省略号、不拼接两句；"
    "连一句都对不上原文，这条方案会被整条退回。\n"
    "【选题质量（决定这条片成不成立）】\n"
    "- 每条方案的 episode_numbers 必须覆盖该故事线的全部关键集（从埋线到反转），"
    "鼓励跨集组合——单集出片讲不完一条因果链；\n"
    "- ending 选这条线最有「接下来会怎样」的一拍（身份/证据刚亮出、当场要揭晓、"
    "人刚赶到），给结尾钩子片留悬念；climax 选冲突最炸、台词最有劲的一句；\n"
    "- 各条方案讲不同的故事线：不同主角关系、不同秘密或不同反转，取材集尽量不重叠；\n"
    "- 方案名与理由只能来自给定转写，禁止编造。\n"
    "【交稿前自检】\n"
    "- 任取两条方案，能不能一句话说出它们讲的是不同的故事线？\n"
    "- 每个 quote 回对应集转写里搜一遍，是不是能原样找到？"
)


class AngleBrief(BaseModel):
    """一条取材角度：界面卡片四要素里的三项（角度名/理由/钩子）+ 取材集 + 叙事母题。
    """

    name: str
    reason: str
    hook: str = ""  # 零文案选线（zero_copy）无钩子：没有旁白去念它
    arc: str = ""
    spine: StorySpine | None = None  # 零文案模式无文案，不强制；解说链必填
    episode_numbers: list[int]
    # 零文案故事线（2026-12-23）：逐句接地的拍点/爆点/结尾；旧冻结 JSON 无此键为空。
    beats: list[StoryBeat] = Field(default_factory=list)
    climax: StoryBeat | None = None
    ending: StoryBeat | None = None
    # 放行但有话说的账（warn 档未接地引文、道具无出处等）：随方案透传到卡片
    # 「证据待核」，不进淘汰路径。旧冻结 JSON 无此键时为空表。
    warnings: list[str] = Field(default_factory=list)
    increment: increment_mod.AngleIncrement | None = None

    def storyline(self) -> Storyline | None:
        """有故事线字段时组装成 PlanData 的形状；全空（旧角度/旧冻结）返回 None。"""
        if not self.beats and self.climax is None and self.ending is None:
            return None
        return Storyline(beats=list(self.beats), climax=self.climax, ending=self.ending)


def prompt_block(
    brief: AngleBrief, *, include_style: bool = True, mode: str = ""
) -> str:
    """卖点角度进成稿 prompt 的措辞；母题结构卡+情绪配方随行（两链共用此通道）。

    情绪配方是母题的从属维度（2026-10-20 裁决）：讲法定了文风跟着讲法走，
    全自动随选题落定——不再逐任务跑独立风格选题（根除风格×母题两个主人
    打架；真机实锤：层层揭皮×爽文向）。``include_style=False`` 用于业主
    显式手选风格：人工意图优先，情绪配方让位（结构卡仍注入）。
    mode（批D #13）：时间序锁死的模式（编排期已按剧集顺序定死时间轴）注明
    「骨架落在详略与钩子上」——母题卡里「把最风光的一幕放开头」是画面重排
    指令，只有剧本驱动（自选集号）与 intro（预告前置）兑现得了。
    """
    arc_block = ""
    card = story_arc.card_of(brief.arc)
    if card is not None:
        arc_block = (
            f"\n叙事母题：{card.name}——{card.essence}"
            f"\n母题结构（全部段落按这个骨架推进，画面锚点随骨架走）：{card.structure}"
        )
        if include_style:
            arc_block += f"\n{card.style}"
    if mode not in ("dialogue_narration", "intro_narration", ""):
        arc_block += (
            "\n（本模式画面顺序已按剧集时间序定死，母题骨架落在详略与钩子上——"
            "「放开头」类的画面重排不执行，把最风光的内容写得更浓就是落点。）"
        )
    spine_block = ""
    asset_text = ""
    if brief.spine is not None:
        spine = brief.spine
        spine_block = (
            "\n故事脊柱（全篇事实以这里为准，措辞自由，不许改事实）："
            f"\n- 主角：{spine.protagonist}"
            f"\n- 他要什么：{spine.goal}"
            f"\n- 对手与关系：{spine.counterpart}"
            f"\n- 钱/物交易：{spine.transaction}"
            f"\n- 反转：{spine.turn}"
            f"\n- 结尾悬念：{spine.cliffhanger}"
            f"\n- 人物表（统一称呼）：{'、'.join(spine.cast) or '未提供'}"
        )
        asset_text = story_contract.asset_block(spine)
    inc_block = ""
    if brief.increment is not None and (
        brief.increment.thesis.strip() or brief.increment.type.strip()
    ):
        inc_block = (
            "\n【本条片增量锚点】"
            f"\n- 主观点：{brief.increment.thesis.strip() or '未指定'}"
            f"\n- 增量类型：{brief.increment.type.strip() or 'thesis'}"
            f"\n- 依据：{brief.increment.basis.strip() or '留空'}"
        )
    return (
        f"\n本条片的取材角度：{brief.name}"
        f"\n这条角度为什么成立：{brief.reason}"
        f"\n开场钩子首句（第一个槽位据此下笔，可改写措辞但不得换卖点）：{brief.hook}"
        + spine_block
        + asset_text
        + arc_block
        + inc_block
    )


def _norm(text: str) -> str:
    return _PUNCT_RE.sub("", text)


def _cast_hints_of(settings: dict[str, str]) -> list[str]:
    """settings 里注入的本剧称呼候选（顿号/逗号/空格分隔）；没有就空表。"""
    raw = str(settings.get("_cast_hints") or "").strip()
    if not raw:
        return []
    for sep in ("，", ",", " "):
        raw = raw.replace(sep, "、")
    return [word.strip() for word in raw.split("、") if word.strip()]


def _name_is_grounded(name: str, transcript_norm: str, allowed_norm: set[str]) -> bool:
    """人物表里的一个称呼，算不算「剧里真有这个人」。

    逐字出现在转写或字幕称呼里是最硬的证据，但字面相等只是「人存在」的充分
    条件，不是必要条件。2026-12-08 现场：剧里喊「妈」，模型在人物表写「岳母」
    （标准亲属称谓），被判「不许给角色起新名」，整个模式零条。

    所以合法来源分三层：
    - 语料里查得到（转写 / 本剧字幕称呼）；
    - 称谓词（岳母、婆婆、老板…）——它的身份是关系/职业，不可能是编出来的人名；
    - 「苏小雅的妈」——owner 必须查得到，指代本身合法。

    「寡妇」「那个女人」「角色A」「龙傲天」字面不接地；是否因此判死由
    ``_validate_spine`` 按证据档位决定（strict 抛错，loose/warn 保留并警告）。
    """
    norm = _norm(name)
    if norm in transcript_norm or norm in allowed_norm:
        return True
    if cast_terms.is_appellation(name):
        return True
    owner = cast_terms.appellation_owner(name)
    if owner is None:
        return False
    owner_norm = _norm(owner)
    return owner_norm in transcript_norm or owner_norm in allowed_norm


def _validate_spine(
    spine: StorySpine,
    transcript: str,
    *,
    allowed: tuple[str, ...] = (),
    policy: EvidencePolicy | None = None,
) -> list[str]:
    """脊柱不是文案：只核对「事实齐全 + 引文真的来自转写」。

    引文是防编造的硬证据。允许模型把转写里的标点/换行改写，不允许换词；
    对不上的角度在选题期就重掷，比写完整篇再复述失败便宜得多。

    ``allowed``：本剧字幕（OCR）里出现过的称呼。转写因说话人聚类塌缩只剩
    「角色A」时，这些是唯一可落地的写法——它们有出处（对白字幕），不是编的。

    ``policy``：证据档位。仅 strict（``enforce=True``）对引文不足/接不上、以及
    人物称呼无出处抛错重掷；loose/warn 不阻断——问题引文从证据中移除，未接地的
    称呼保留在人物表并追加警告（cast 同时是关系账的端点键，不能像引文那样删除）。
    人物表数量、必填槽位、关系端点等结构校验与档位无关，始终硬抛。
    """
    policy = policy or EvidencePolicy()
    for key in _SPINE_REQUIRED:
        value = str(getattr(spine, key) or "").strip()
        if not value or value == "没有":
            if key == "transaction" and not policy.enforce:
                # 没有交易的线本来就多：模型漏填不判死，补「没有」继续。
                spine.transaction = "没有"
            else:
                raise ValueError(f"spine.{key} 为空：这条角度没有主动目标或不完整，换线")
        # 长度只截断不抛：这条线的事实已经成立，句子啰嗦不该让整条角度陪葬。
        if len(value) > _MAX_SPINE_CHARS:
            setattr(spine, key, grounding.truncate(value, _MAX_SPINE_CHARS))
    warnings: list[str] = []
    cast = [name.strip() for name in spine.cast if name.strip()]
    if len(cast) < 2:
        raise ValueError("spine.cast 至少 2 人：主角、对手/关键人要先定称呼")
    transcript_norm = _norm(transcript)
    allowed_norm = {_norm(name) for name in allowed if name.strip()}
    invented = [
        name for name in cast if not _name_is_grounded(name, transcript_norm, allowed_norm)
    ]
    if invented:
        if policy.enforce:
            raise ValueError(
                f"spine.cast 有名字不在转写里：{invented[0]!r}——不许给角色起新名"
            )
        # 自动档不为一个称呼措辞废整条选题：cast 是关系结构的键，保留原名并打标，
        # 由方案卡提示人工核对；成稿层可改用稳定的通俗代称。
        shown = "、".join(invented[:3])
        warnings.append(
            f"人物称呼 {shown} 未在转写/字幕中逐字核实，可能是概括、化名或 ASR 漏字，"
            "已保留并标记，成稿请统一为稳定代称"
        )
    if len(spine.evidence) < policy.min_quotes:
        if policy.enforce:
            requirement = (
                "至少 2 句"
                if policy.min_quotes == _DEFAULT_EVIDENCE_MIN_QUOTES
                else f"至少 {policy.min_quotes} 句"
            )
            raise ValueError(f"spine.evidence {requirement}：事实要指回转写")
        if spine.evidence:
            warnings.append(
                f"支撑台词不足 {policy.min_quotes} 句（实有 {len(spine.evidence)} 句），"
                "证据待人工核对"
            )
    grounded: list[str] = []
    missing: list[str] = []
    for quote in spine.evidence:
        source = angle_evidence.ground_evidence(
            quote, transcript, threshold=policy.threshold
        )
        if source is None:
            missing.append(quote)
        else:
            grounded.append(source)
    if missing:
        sample = missing[0][:40]
        if policy.enforce:
            raise ValueError(
                f"spine.evidence 有 {len(missing)} 句不在转写原文里：{sample!r}"
                "——必须来自转写，不能概括或编造"
            )
        # loose/warn：不判死，未核实句子不回填、不进入文案证据，只留警告上卡片。
        warnings.append(
            f"{len(missing)} 句支撑台词未能在转写中核实，已从证据中移除：{sample!r}"
        )
    spine.evidence = grounded
    return warnings


def _episode_transcript_text(episode: dict[str, Any]) -> str:
    """单集完整转写（不做提示词取样）：接地要拿全量原句对，不能只对进 prompt 的摘录。"""
    lines: list[str] = []
    for seg in episode.get("segments") or ():
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start_text = scriptwriter.clock(float(seg.get("start", 0)))
        end_text = scriptwriter.clock(float(seg.get("end", 0)))
        span = f"{start_text}-{end_text}"
        speaker = str(seg.get("speaker") or "").strip()
        prefix = f"[{speaker}] " if speaker else ""
        lines.append(f"{span} {prefix}{text}")
    return "\n".join(lines)


def _episode_transcripts_of(episode_inputs: list[dict[str, Any]]) -> dict[int, str]:
    """集号 → 该集完整转写（带时间戳前缀，供 angle_evidence.ground_evidence 逐句接地）。"""
    return {int(ep["number"]): _episode_transcript_text(ep) for ep in episode_inputs}


# 零文案故事线至少几个拍点：一个埋线、一个升级，两条才称得上「线」。
_MIN_STORY_BEATS = 2


def _ground_line_beat(
    beat: StoryBeat,
    *,
    label: str,
    numbers: list[int],
    episode_transcripts: dict[int, str],
    policy: EvidencePolicy,
) -> tuple[StoryBeat | None, str | None, str]:
    """校验并接地一个故事线拍点：返回 (接地后的拍点, 错误, 警告)。

    拍点集号必须落在本条角度的取材集里，引文必须在该集转写里逐字（容忍 ASR
    同音/虚词差异）找到。strict 档对不上即判这条角度不合格；loose/warn 档丢弃
    这个拍点并留一条警告（未接地的引文不喂给剪辑层，但不因一句引文判死整条）。
    """
    episode = int(beat.episode)
    quote = str(beat.quote or "").strip()

    def _tolerate(message: str) -> tuple[StoryBeat | None, str | None, str]:
        if policy.enforce:
            return None, message, ""
        return None, None, f"{message}（已忽略，不影响本条继续）"

    if not quote:
        return _tolerate(f"{label} 的 quote 为空")
    if episode not in numbers:
        return _tolerate(f"{label} 的第 {episode} 集不在 episode_numbers {numbers} 里")
    transcript = episode_transcripts.get(episode, "")
    if not transcript:
        return _tolerate(f"{label} 的第 {episode} 集没有台词转写，无从接地")
    source = angle_evidence.ground_evidence(quote, transcript, threshold=policy.threshold)
    if source is None:
        sample = quote[:40]
        return _tolerate(
            f"{label} 的引文未能在第 {episode} 集转写中核实（与原文对不上）：{sample!r}"
            "——quote 应逐字摘自对应集台词原文"
        )
    return StoryBeat(episode=episode, quote=source), None, ""


def _validate_storyline(
    candidate: AngleBrief,
    *,
    numbers: list[int],
    episode_transcripts: dict[int, str],
    policy: EvidencePolicy,
) -> tuple[Storyline | None, list[str]]:
    """零文案故事线逐句接地（2026-12-23）：拍点/爆点/结尾都必须是该集台词原文。

    旧形状（没有 beats/climax/ending：旧冻结 briefs 或用户自定义提示词）原样
    放行返回 None——没有故事线时剪辑层退回老的时间序高光合集，不因升级把老
    配置判死。只要有任一项新字段，就按新契约验收：beats≥2、climax、ending
    均必填且逐句接地。
    """
    has_any = bool(candidate.beats) or candidate.climax is not None or candidate.ending is not None
    if not has_any:
        return None, []
    warnings: list[str] = []
    beats: list[StoryBeat] = []
    episodes = sorted(set(numbers))
    for index, beat in enumerate(candidate.beats, start=1):
        grounded, error, warning = _ground_line_beat(
            beat,
            label=f"beats[{index}]",
            numbers=episodes,
            episode_transcripts=episode_transcripts,
            policy=policy,
        )
        if error:
            raise ValueError(error)
        if warning:
            warnings.append(warning)
        if grounded is not None:
            beats.append(grounded)
    if len(beats) < _MIN_STORY_BEATS:
        message = (
            f"故事线 beats 至少 {_MIN_STORY_BEATS} 个扎根拍点（实有 {len(beats)} 个）："
            "一条线要能看出从埋线到升级"
        )
        if policy.enforce:
            raise ValueError(message)
        # warn 档只记账不判死：保留已接地的拍点（0 个也算），由剪辑层按已有拍点选窗。
        warnings.append(message)
    beats.sort(key=lambda item: item.episode)
    climax: StoryBeat | None = None
    if candidate.climax is None:
        message = "故事线缺 climax：这条线最强冲突那一句没给出"
        if policy.enforce:
            raise ValueError(message)
        warnings.append(f"{message}（已跳过 climax，按其余拍点继续）")
    else:
        grounded, error, warning = _ground_line_beat(
            candidate.climax,
            label="climax",
            numbers=episodes,
            episode_transcripts=episode_transcripts,
            policy=policy,
        )
        if error:
            raise ValueError(error)
        if warning:
            warnings.append(warning)
        climax = grounded
    ending: StoryBeat | None = None
    if candidate.ending is None:
        message = "故事线缺 ending：这条线停在哪一句没给出"
        if policy.enforce:
            raise ValueError(f"{message}（结尾钩子片靠它卡悬念）")
        warnings.append(f"{message}（已跳过 ending，按其余拍点继续）")
    else:
        grounded, error, warning = _ground_line_beat(
            candidate.ending,
            label="ending",
            numbers=episodes,
            episode_transcripts=episode_transcripts,
            policy=policy,
        )
        if error:
            raise ValueError(error)
        if warning:
            warnings.append(warning)
        ending = grounded
    if climax is None and ending is None:
        return None, warnings
    return Storyline(beats=beats, climax=climax, ending=ending), warnings


def _validate_relationships(spine: StorySpine) -> None:
    """关系账不是人物表：两端必须已定称呼，且写出具体关系。

    cast 已在 ``_validate_spine`` 里逐名核对过转写，这里只查两端是否落在同一个人物表；
    不给模型用「那个女人」「老板」这类未定称呼再开一条无主关系。
    """
    if not spine.relationships:
        raise ValueError("spine.relationships 至少 1 条：这条片靠谁和谁的关系成立")
    cast = {_norm(name) for name in spine.cast if name.strip()}
    for edge in spine.relationships:
        source = edge.source.strip()
        target = edge.target.strip()
        relation = edge.relation.strip()
        if not source or not target:
            raise ValueError("spine.relationships 有关系边缺 source/target")
        if _norm(source) == _norm(target):
            raise ValueError(f"spine.relationships 自指：{source!r} 不能只连自己")
        if _norm(source) not in cast or _norm(target) not in cast:
            raise ValueError(
                f"spine.relationships 端点不在 cast：{source!r}→{target!r}"
                "——先定人物表，再写关系"
            )
        if not relation:
            raise ValueError(f"spine.relationships 缺 relation：{source}→{target}")
        if len(relation) > _MAX_RELATION_CHARS:
            edge.relation = grounding.truncate(relation, _MAX_RELATION_CHARS)


def _validate_evidence_props(spine: StorySpine, transcript: str) -> list[str]:
    """道具必须是剧里拍得到的东西：结构要齐，出处只留痕。

    结构（谁拿着、第一次在哪、此刻什么状态）缺了，这条角度还没长成，照旧重掷。
    但「名字逐字在转写里」这条判据按后果重新定价：名字换个说法观众几乎感知不到，
    为它判死一整条片不划算（2026-12-08「证据道具「手机」不在转写原文里」直接
    吃掉一个模式）。四层归因见 ``angle_grounding.prop_is_grounded``，都不中只留痕。
    """
    if not spine.evidence_props:
        raise ValueError("spine.evidence_props 至少 1 件：没有物证，结尾就没有可拍的结果")
    transcript_norm = _norm(transcript)
    seen: set[str] = set()
    warnings: list[str] = []
    for prop in spine.evidence_props:
        prop_id = prop.prop_id.strip()
        name = prop.name.strip()
        if not prop_id:
            raise ValueError("spine.evidence_props 有道具缺 prop_id")
        if prop_id in seen:
            raise ValueError(f"spine.evidence_props 的 prop_id 重复：{prop_id!r}")
        if not name:
            raise ValueError(f"证据道具 {prop_id!r} 缺 name")
        if len(name) > _MAX_PROP_NAME_CHARS:
            name = grounding.truncate(name, _MAX_PROP_NAME_CHARS)
            prop.name = name
        if not prop.owner.strip():
            raise ValueError(f"证据道具「{name}」缺 owner：此刻在谁手里")
        if not prop.first_seen.strip():
            raise ValueError(f"证据道具「{name}」缺 first_seen：第一次在哪出现")
        if not prop.status.strip():
            raise ValueError(f"证据道具「{name}」缺 status：埋下/被抢/亮出/已兑现")
        grounded = grounding.prop_is_grounded(
            _norm(name),
            owner_norm=_norm(prop.owner),
            first_seen=prop.first_seen,
            transcript_norm=transcript_norm,
        )
        if not grounded:
            warnings.append(grounding.prop_warning(name))
        seen.add(prop_id)
    return warnings


def _validate_assets(spine: StorySpine, transcript: str) -> list[str]:
    """关系账 + 证据道具：选题期一起验收，缺一层就说明这条角度还没长成。"""
    _validate_relationships(spine)
    return _validate_evidence_props(spine, transcript)

_SPINE_FIELDS = (
    "protagonist",
    "goal",
    "counterpart",
    "transaction",
    "turn",
    "cliffhanger",
    "cast",
    "evidence",
    "relationships",
    "evidence_props",
)


def _hoist_spine(item: dict[str, Any]) -> dict[str, Any]:
    """把平铺在角度上的 spine 字段收进 ``spine``。

    模型按扁平 schema 输出（2026-12-08：五层嵌套时 deepseek-flash 每条角度都
    少写一个 ``}``，``angles`` 数组提前闭合，任何 k 都必然解析失败）；旧 prompt、
    旧 override 的嵌套写法原样放行，两种形状都收。
    """
    if isinstance(item.get("spine"), dict):
        return item
    spine = {field: item[field] for field in _SPINE_FIELDS if field in item}
    if not spine:
        return item
    rest = {key: value for key, value in item.items() if key not in _SPINE_FIELDS}
    rest["spine"] = spine
    return rest


def _accept_angle(
    item: Any,
    *,
    known_numbers: set[int],
    excluded: list[str],
    zero_copy: bool,
    transcript: str,
    allowed_cast: tuple[str, ...],
    seen: set[str],
    arc_seen: dict[str, int],
    policy: EvidencePolicy | None = None,
    episode_transcripts: dict[int, str] | None = None,
) -> tuple[AngleBrief, list[str]]:
    """验收单条角度；不合格就抛，由 ``_sanitize`` 记下原因后跳过这一条。

    ``seen``/``arc_seen`` 只在这条验收通过后才记账——被淘汰的条目不占用
    名字与母题额度，否则一次误杀会把后面合法的同名字段也带死。

    返回 ``(brief, warnings)``：警告是「放行但有话说」的账（道具没出处一类），
    不进淘汰路径——它们的漏放代价远小于判死的代价。
    """
    if not isinstance(item, dict):
        raise ValueError("angles 里存在非对象项")
    item = _hoist_spine(item)
    try:
        candidate = AngleBrief.model_validate(item)
    except ValidationError as exc:
        raise ValueError(f"角度项字段不合法：{exc}") from exc
    # 展示字段超长一律截断：长度是最便宜的失败，却曾放在最贵的位置（整批作废）。
    name = grounding.truncate(candidate.name.strip(), _MAX_NAME_CHARS)
    reason = grounding.truncate(candidate.reason.strip(), _MAX_REASON_CHARS)
    hook = grounding.truncate(candidate.hook.strip(), _MAX_HOOK_CHARS)
    arc = candidate.arc.strip()
    numbers = sorted(set(candidate.episode_numbers))
    if not name or not reason:
        raise ValueError("角度名、理由都不得为空")
    if not zero_copy and not hook:
        raise ValueError("角度名、理由、钩子首句都不得为空")
    if not zero_copy:
        # 模型常只抄中文名（「蓄力爆发」）甚至把「名(id)」整串抄回来；
        # 只认 id 会把合法角度判成「母题不认识」整批作废。
        resolved_arc = story_arc.resolve(arc)
        if resolved_arc is None:
            raise ValueError(f"角度「{name}」的母题不认识：{arc!r}（必须从母题菜单里选）")
        arc = resolved_arc
    if not zero_copy and candidate.spine is None:
        raise ValueError(f"角度「{name}」没有 spine：先定主角目标再写文案")
    if name in seen:
        raise ValueError(f"角度名重复：{name}（同名即同卖点）")
    if name in excluded:
        raise ValueError(f"角度「{name}」已被排除，不得重复提出")
    if not numbers:
        raise ValueError(f"角度「{name}」没有给出取材集")
    unknown = [number for number in numbers if number not in known_numbers]
    if unknown:
        raise ValueError(f"角度「{name}」取材集不存在：{unknown}")
    warnings: list[str] = []
    storyline: Storyline | None = None
    if zero_copy:
        # 零文案故事线逐句接地（旧形状无新字段时返回 None，走老的时间序高光）。
        storyline, line_warnings = _validate_storyline(
            candidate,
            numbers=numbers,
            episode_transcripts=episode_transcripts or {},
            policy=policy or EvidencePolicy(),
        )
        warnings.extend(line_warnings)
    if not zero_copy and candidate.spine is not None:
        evidence_warnings = _validate_spine(
            candidate.spine,
            transcript,
            allowed=allowed_cast,
            policy=policy,
        )
        try:
            asset_warnings = _validate_assets(candidate.spine, transcript)
        except ValueError as exc:
            if policy is not None and policy.enforce:
                raise
            # 关系账/道具账缺项不该吃掉整条角度：宽松档降为提示，继续出方案。
            asset_warnings = [f"关系或道具信息不完整，已保留方案：{exc}"]
        warnings = [*evidence_warnings, *asset_warnings]
    if not zero_copy and arc_seen.get(arc, 0) >= 2:
        message = (
            f"母题「{arc}」在本批出现 {arc_seen[arc] + 1} 次（建议上限 2）："
            "同骨架多条角度容易伪多样性"
        )
        if policy is not None and policy.enforce:
            raise ValueError(message)
        warnings.append(message)
    seen.add(name)
    arc_seen[arc] = arc_seen.get(arc, 0) + 1
    inc = None
    raw_inc = candidate.increment
    if raw_inc is not None and not zero_copy:
        kind = str(raw_inc.type or "").strip().lower()
        if kind not in ("analysis", "thesis", "context", "comparison", "real_world", "reframe"):
            kind = "thesis" if str(raw_inc.thesis or "").strip() else ""
        thesis = grounding.truncate(str(raw_inc.thesis or "").strip(), 80)
        basis = grounding.truncate(str(raw_inc.basis or "").strip(), 60)
        if kind and (thesis or basis):
            inc = increment_mod.AngleIncrement(type=kind, thesis=thesis, basis=basis)
    brief = AngleBrief(
        name=name,
        reason=reason,
        hook=hook,
        arc="" if zero_copy else arc,
        spine=None if zero_copy else candidate.spine,
        episode_numbers=numbers,
        beats=[] if storyline is None else list(storyline.beats),
        climax=None if storyline is None else storyline.climax,
        ending=None if storyline is None else storyline.ending,
        warnings=warnings,
        increment=inc,
    )
    return brief, warnings


def _sanitize(
    raw: Any,
    *,
    k: int,
    known_numbers: set[int],
    excluded: list[str],
    zero_copy: bool = False,
    transcript: str = "",
    allowed_cast: tuple[str, ...] = (),
    policy: EvidencePolicy | None = None,
    episode_transcripts: dict[int, str] | None = None,
) -> list[AngleBrief]:
    """逐条验收：坏的那条只淘汰自己，凑够 K 条就交付，凑不够才抛。

    原来「任何一条不合格即整批不合格」，代价与收益不成比例：界面上每个模式
    K=1，一条称谓措辞之争就吃掉整个模式，而重掷一次往往只是换个错法。把
    「不拿残缺的凑数」守住——凑不够照样抛，并把全部失败原因带进重试。
    """
    items = raw.get("angles") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError("选题未返回 angles 数组")
    if len(items) < k:
        raise ValueError(f"选题只给出 {len(items)} 条角度，要求 {k} 条")
    briefs: list[AngleBrief] = []
    rejects: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()
    arc_seen: dict[str, int] = {}
    for item in items:
        if len(briefs) >= k:
            break
        try:
            brief, warnings = _accept_angle(
                item,
                known_numbers=known_numbers,
                excluded=excluded,
                zero_copy=zero_copy,
                transcript=transcript,
                allowed_cast=allowed_cast,
                seen=seen,
                arc_seen=arc_seen,
                policy=policy,
                episode_transcripts=episode_transcripts,
            )
        except (ValueError, TypeError) as exc:
            rejects.append(str(exc))
            continue
        briefs.append(brief)
        notes.extend(warnings)
    if len(briefs) < k:
        detail = "；".join(dict.fromkeys(rejects)) or "没有可用角度"
        raise ValueError(
            f"只产出 {len(briefs)} 条合格角度（要求 {k} 条）：{detail}。"
            "可以少生成几条、分批出方案，或在规划底栏/设置里把证据校验改为「宽松」后重试。"
        )
    if notes:
        # 放行但有话说：进日志（任务留痕里看得到），不进淘汰路径，也不改角度内容。
        logging.getLogger(__name__).warning("选题提示：%s", "；".join(dict.fromkeys(notes)))
    return briefs


def _shift_block(settings: dict[str, str]) -> str:
    """选段偏移（narration.angle_shift="1"，默认关）：全剧最著名的桥段是全行业
    解说都选的撞车重灾区；开了以后往次级冲突/支线/前期铺垫偏移找切入点。
    是「倾向」不是硬规则，钩子吸引力约束原样生效——对吸引力有张力，所以
    不做默认，交给用户权衡。
    """
    if str(settings.get("narration.angle_shift") or "").strip() != "1":
        return ""
    return (
        "\n取材偏移（重要）：全剧最著名、被反复解说的桥段尽量不作主角度，"
        "优先从次级冲突、支线人物、前期铺垫里找有差异化的切入点；"
        "钩子吸引力要求不放松，找到的切入点仍必须自带冲突。"
    )


def _prompt(
    *,
    settings: dict[str, str],
    mode: str,
    mode_label: str,
    k: int,
    promo_task: str,
    profiles_block: str,
    shift_block: str,
    excluded_block: str,
    cast_hints: list[str],
    transcript: str,
    line_block: str = "",
    candidates_block: str = "",
    guide_block: str = "",
) -> str:
    """选题的 user prompt：拼装与取样规则分开，规则块各由调用方算好传进来。"""
    hints_block = (
        f"\n本剧字幕里出现过的称呼（可直接当人物表用）：{'、'.join(cast_hints)}\n"
        if cast_hints
        else ""
    )
    return (
        f"项目：{str(settings.get('_project_name') or '')}"
        f"\n模式：{mode_label}（{mode}）\n"
        f"需要 {k} 条卖点互异的取材角度。\n"
        + promo_task_rules.block(promo_task)
        + "每条角度的 episode_numbers 给出这条片要用到的全部集号（至少一个，可多个）："
        "一条方案可以从多集取画面拼在同一条时间轴上。\n"
        + line_block
        + candidates_block
        + f"{profiles_block}"
        f"{hints_block}"
        f"{shift_block}"
        f"{guide_block}"
        f"{excluded_block}\n"
        f"台词转写：\n{transcript}"
    )


def _retry_prompt(base: str, last_error: str, *, zero_copy: bool = False) -> str:
    """首轮原样，重试时把上一轮校验失败原因钉进提示词末尾。

    模型看不见校验器，同一段提示词重问一遍只会重复同一个错
    （实机：两次都写「寡妇」这类转写里没有的角色名）。
    """
    if not last_error:
        return base
    if zero_copy:
        return (
            f"{base}\n\n上一轮输出没通过校验：{last_error}\n"
            "请按上面的要求重出：只输出完整 JSON；每条的 beats（≥2）/climax/ending "
            "都要带 episode 与 quote，episode 落在该条 episode_numbers 内，"
            "quote 逐字摘自对应集台词转写原句（不改写、不概括、不加省略号）。"
        )
    return (
        f"{base}\n\n上一轮输出没通过校验：{last_error}\n"
        "请按上面的要求重出：只输出完整 JSON；人物表里的每个名字必须是台词转写里"
        "出现过的名字，或标准亲属/职业称谓（岳母、婆婆、老板…）；不许自己起名，"
        "也不许写「寡妇」「那个女人」这类没有出处的代称。"
    )


def _run_angle_attempts(
    llm: Any,
    system: str,
    user_prompt: str,
    transcript: str,
    episode_inputs: list[dict[str, Any]],
    *,
    k: int,
    known_numbers: set[int],
    excluded: list[str],
    zero_copy: bool,
    cast_hints: tuple[str, ...],
    build_prompt: Callable[[str], str],
    policy: EvidencePolicy | None = None,
    episode_transcripts: dict[int, str] | None = None,
) -> tuple[list[AngleBrief] | None, list[dict[str, Any]], bool, Exception | None, str]:
    """选题请求 + 校验重试；上下文超限时压缩转写与输出预算。"""
    attempts: list[dict[str, Any]] = []
    briefs: list[AngleBrief] | None = None
    last_error = ""
    last_exc: Exception | None = None
    compacted = False
    max_tokens = ANGLE_MAX_TOKENS
    prompt = user_prompt
    for attempt in range(_ATTEMPTS):
        if attempt > 0 and isinstance(last_exc, LlmContextOverflow) and not compacted:
            transcript = scriptwriter.format_transcript_episodes(
                episode_inputs,
                total_cap=_COMPACT_TOTAL_CAP,
                episode_cap=_COMPACT_EPISODE_CAP,
                min_lines_per_episode=1,
            )
            user_prompt = build_prompt(transcript)
            max_tokens = _COMPACT_MAX_TOKENS
            compacted = True
            last_error = ""
        prompt = _retry_prompt(user_prompt, last_error, zero_copy=zero_copy)
        try:
            set_prompt_key("prompt.angles_system")
            raw = llm.chat_json(
                system,
                prompt,
                max_tokens=max_tokens,
                thinking_disabled=ANGLE_THINKING_OFF,
            )
            briefs = _sanitize(
                raw,
                k=k,
                known_numbers=known_numbers,
                excluded=excluded,
                zero_copy=zero_copy,
                transcript=transcript,
                allowed_cast=cast_hints,
                policy=policy,
                episode_transcripts=episode_transcripts,
            )
        except (LlmUnavailable, ValueError, TypeError, KeyError) as exc:
            last_exc = exc
            last_error = f"{type(exc).__name__}: {exc}"
            entry: dict[str, Any] = {"error": last_error}
            if isinstance(exc, LlmUnavailable):
                if exc.raw_head:
                    entry["raw_head"] = exc.raw_head
                if exc.finish_reason:
                    entry["finish_reason"] = exc.finish_reason
            attempts.append(entry)
            continue
        attempts.append({"raw": raw, "accepted": True})
        break
    return briefs, attempts, compacted, last_exc, prompt


def select_angles(
    mode: str,
    *,
    mode_label: str,
    k: int,
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
    excluded: list[str],
    trace_dir: Path | None = None,
    zero_copy: bool = False,
    promo_task: str = "",
    recent: list[str] | None = None,
    candidates: list[dict[str, Any]] | None = None,
) -> list[AngleBrief]:
    """为一个模式选出 K 条互异角度；答不出互异就抛，不凑数。

    ``zero_copy``（raw_clip）：换零文案专用提示词——只挑
    跨集冲突链并命名，不付母题菜单/钩子/句式约束的成本（那些无处落地）；
    验收同步放宽 hook/arc（见 _sanitize）。``promo_task``（一剧三版）：
    只影响选题与结尾类型，不携带任何秒数目标。
    """
    if k < 1:
        raise ValueError(f"方案数 k 必须 ≥ 1，实得 {k}")
    if not episode_inputs:
        raise ValueError("没有带转写的已完成集，无从选题")
    # 冻结角度回放（评测协议）：评测跑批把已选题的 briefs 挂进 settings，
    # 跨版本复用同一组角度——严格 A/B 只剩「提示词版本」一个变量。
    frozen_json = str(settings.get("_frozen_briefs_json") or "")
    if frozen_json:
        by_mode = json.loads(frozen_json)
        frozen = [
            AngleBrief.model_validate(item) for item in (by_mode.get(mode) or [])
        ]
        if len(frozen) < k:
            raise ValueError(
                f"冻结角度不足：{mode} 需 {k} 条，实得 {len(frozen)}——"
                "请用新的角度集重跑两版，不要混用"
            )
        return frozen[:k]
    transcript = scriptwriter.format_transcript_episodes(episode_inputs)
    if not transcript:
        raise ValueError("选题无米下锅：所有集都没有台词转写")
    known_numbers = {int(episode["number"]) for episode in episode_inputs}
    profiles = episode_profiles_block(episode_inputs)
    profiles_block = (
        f"\n各集档案（冲突高峰与高光的时间窗——"
        f"{'故事线关键集落在哪些集' if zero_copy else '母题关键拍落在哪些集'}，"
        f"看这里定，别凭台词猜）：\n{profiles}\n"
        if profiles
        else ""
    )
    excluded_block = (
        f"\n已存在、不得重复的角度：{'、'.join(excluded)}" if excluded else ""
    )
    # 跨批软避重（2026-12-23）：最近几批生成过的故事线写进提示词，让模型优先换线；
    # 不放进 excluded——软避是「尽量换」，硬避（已导出）走 excluded。
    recent_block = (
        f"\n近期已生成过、尽量换一条不同故事线：{'、'.join(recent)}" if recent else ""
    )
    line_block = (
        "\n每条方案还必须交出一条可剪的故事线：\n"
        "- beats：2~4 个关键拍点（前因→升级，按集号顺序）；\n"
        "- climax：这条线最强冲突那一句；\n"
        "- ending：这条线停在哪一句（优先这条线最后一集里让观众悬着未决的那一拍）。\n"
        '每个拍点写成 {"episode": 集号, "quote": "该集台词原文一句"}；'
        "quote 必须逐字摘自对应集台词转写（整句原样，不改写、不概括、不加省略号），"
        "episode 必须落在本条 episode_numbers 里。\n"
        if zero_copy
        else ""
    )
    candidates_block = (
        "\n已沉淀的故事线候选（优先从中挑选：可直接沿用其中的 name / episode_numbers / "
        "beats / climax / ending；若候选已被排除或确实不合适，再新开线，新线不得与候选重复）：\n"
        + json.dumps(candidates, ensure_ascii=False)
        + "\n"
        if zero_copy and candidates
        else ""
    )
    shift_block = _shift_block(settings)
    # 证据接地档位（strict/loose/warn + 阈值/句数自定义）：本次选题全程同一口径。
    policy = evidence_policy(settings)
    episode_transcripts = _episode_transcripts_of(episode_inputs)
    # 剧里怎么喊人（OCR 字幕条派生）：转写只有「角色A」时，这是模型唯一能
    # 落地的合法称呼；不提供就只能自己编「寡妇」「老板」这类身份代称。
    cast_hints = _cast_hints_of(settings)
    guide_block = "" if zero_copy else increment_mod.angle_guide(settings)

    def build_prompt(transcript_text: str) -> str:
        return _prompt(
            settings=settings,
            guide_block=guide_block,
            mode=mode,
            mode_label=mode_label,
            k=k,
            promo_task=promo_task,
            profiles_block=profiles_block,
            shift_block=shift_block,
            excluded_block=excluded_block + recent_block,
            cast_hints=cast_hints,
            transcript=transcript_text,
            line_block=line_block,
            candidates_block=candidates_block,
        )

    user_prompt = build_prompt(transcript)
    llm = client_for(settings, min_timeout_s=ANGLE_LLM_TIMEOUT_S, site="取材角度")
    system = llm_prompts.system_override(settings, "prompt.angles_system") or (
        _REEL_SYSTEM_PROMPT if zero_copy else _SYSTEM_PROMPT
    )
    briefs, attempts, compacted, last_exc, prompt = _run_angle_attempts(
        llm,
        system,
        user_prompt,
        transcript,
        episode_inputs,
        k=k,
        known_numbers=known_numbers,
        excluded=excluded,
        zero_copy=zero_copy,
        cast_hints=tuple(cast_hints),
        build_prompt=build_prompt,
        policy=policy,
        episode_transcripts=episode_transcripts,
    )
    stamp = time.strftime("%m%d_%H%M%S")
    dump_trace(
        trace_path(trace_dir, f"llm_angles_{mode}_{stamp}.json"),
        {"system": system, "user": prompt, "attempts": attempts, "compacted": compacted},
    )
    if briefs is None:
        detail = "；".join(str(item["error"]) for item in attempts)
        if isinstance(last_exc, LlmContextOverflow):
            raise ValueError(
                f"选题未产出 {k} 条合格角度：LLM 上下文超限，已压缩转写仍超出模型上限；"
                "请换用更长上下文的模型，或减少单批选题的集数"
            )
        raise ValueError(f"选题未产出 {k} 条合格角度：{detail}")
    return briefs
