"""复述测试（closed-book retell）：文案可懂度的黑盒质检。

方法：把解说旁白交给一个不带上下文的 LLM，让它模拟「普通观众只听一遍、
不能回看」，复述主线（谁、要什么、交易、结尾卡在哪），标注感受流卡点。
卡点与缺口只能引用旁白；〔原声〕摘录只作理解上下文，不参与引用与计数，
避免拿 ASR 转写噪声判旁白。

定位：软质检。结论写 trace 供审计与观测，不阻塞出片；不达标的重写循环
由调用方按缺口类型决定修文案还是回选题。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from dramaclip.engines.llm_trace import set_prompt_key
from dramaclip.engines.semantic.llm_client import LlmClient

# 感受流卡点 ≥ 此数判 fail：单点卡顿可能是观众个体差异，密集卡点说明稿子没写明白
_FAIL_CONFUSIONS = 4
_ANSWER_KEYS = ("protagonist", "goal", "transfer", "unresolved")
_EMPTY_ANSWERS = {"", "没记住", "不知道", "不清楚", "无法判断", "说不清"}
_PUNCT = re.compile(r"[\s，。！？、：；…—“”‘’（）()·,.:;!?\"']+")


def _norm(text: str) -> str:
    return _PUNCT.sub("", str(text or ""))


def _grounded(quote: str, narration_norm: str) -> bool:
    """引用必须能在旁白里找到：裁判会改写原句或误引原声，代码不能照单全收。"""
    quote_norm = _norm(quote)
    return bool(quote_norm) and quote_norm in narration_norm


@dataclass
class RetellReport:
    """复述测试结论：复述全文 + 四项事实答案 + 旁白内卡点 + 代码 verdict。"""

    retell: str
    answers: dict[str, str] = field(default_factory=dict)
    confusions: list[dict[str, str]] = field(default_factory=list)
    #: 裁判写了、但不在旁白原文的卡点：只留痕，不进重写反馈、不计入阈值
    ungrounded: list[dict[str, str]] = field(default_factory=list)
    passed: bool = False
    reasons: list[str] = field(default_factory=list)
    #: 目标/结尾无法从旁白复述时，裁判眼里「最该交代却没交代」的旁白原句
    goal_gap: str = ""
    suspense_gap: str = ""
    #: 原地打转：只是把前文说过的事换个说法再说一遍、没有推进的原句（2026-12-08）
    flat: list[dict[str, str]] = field(default_factory=list)
    #: 层次错位：第一段就把后面的答案/「后来」说了出来（2026-12-08）
    spoiler: str = ""

    def answer(self, key: str) -> str:
        return str(self.answers.get(key) or "").strip()

    def summary_line(self) -> str:
        if self.passed:
            return f"复述测试通过（卡点 {len(self.confusions)} 处）"
        return (
            f"复述测试未通过（{'；'.join(self.reasons)}"
            f"；卡点 {len(self.confusions)} 处）"
        )

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


_SYSTEM_PROMPT = """你是一位从没看过这部短剧的普通观众。下面给你一段「解说视频的文字稿」：
【解说旁白】是观众实际听到的解说；如果另附【原声摘录】，那只是帮你理解剧情的补充，
可能有转写噪声，不能当作旁白原文。
规则：只能按顺序读一遍（模拟只听一遍语音、不能回看、不能暂停），读完后凭记忆作答，不许翻回去核对。
注意：解说稿是导看不是复刻——讲到高潮前收住、留悬念吊人去看全集是正常设计。
判断「结尾是否成立」看的是：主角当下的处境是否清楚、接下来要面对什么是否有钩子；
不要求稿子交代大结局。

读完后只输出 JSON（不要多余文字）：
{
  "retell": "用自己的话复述主线：主角是谁、想要什么、此刻处境、结尾悬念。没记住就写『没记住』",
  "answers": {
    "protagonist": "主角是谁：名字 + 身份 + 和谁是什么关系；没记住留空",
    "goal": "这一条里他最想做成/保住什么；没记住留空",
    "transfer": "钱/物从谁到谁、条件是什么；本条没有这类交易就写『没有』",
    "unresolved": "结尾卡在哪个未决动作；没记住留空"
  },
  "confusions": [
    {
      "quote": "让你卡住的【解说旁白】原句片段（一字不差摘录，不许改写，不许引【原声摘录】）",
      "issue": "unclear|persona_mix|dense|boring|jump",
      "note": "一句话说明为什么卡"
    }
  ],
  "goal_gap": "goal 答不出时，引用旁白里最该交代目标、却没交代的原句；答得出留空",
  "suspense_gap": "unresolved 答不出时，引用旁白里最该交代处境或悬念的原句；答得出留空",
  "progression": {
    "flat": [
      {
        "quote": "只是把前文说过的事换个说法再说一遍、没带来新信息的旁白原句（一字不差）",
        "note": "一句话说明为什么算原地打转"
      }
    ],
    "spoiler": "第一段就把后面的答案、结局或「后来怎么了」说了出来？有就摘那一句；没有留空"
  }
}
issue 含义：unclear=没讲明白；persona_mix=人物记混或指代不清；dense=信息太密；
boring=流水账走神；jump=跳接突兀。
confusions 只记真实的卡点，没有就给空数组；不要为了凑数编造卡点。
progression 只判「有没有往前推」：解说稿本来就该一段推进一层，一段只是把上一段
换个说法再说一遍，观众就会拖走；第一段先给结果可以（悬念式开场），但把「为什么」
和「后来」提前说完就泄底了。都没有就给空数组和空串。
所有 quote / gap 必须从【解说旁白】原文摘录，不要概括，不要编一句不存在的话。"""


def retell_check(
    narration: str,
    client: LlmClient,
    *,
    audio_context: str = "",
) -> RetellReport:
    """旁白 → 无上下文复述测试；LLM 输出畸形按降级处理（软质检不硬断）。

    判「结尾」用悬念而非结局：导看型解说按设计不讲结局（不剧透铁律），问
    「结局如何」会让每篇合规稿都系统性挂掉并把重写反馈推向剧透。
    """
    set_prompt_key("prompt.retell_system")
    user = f"【解说旁白】\n{narration.strip()}"
    if audio_context.strip():
        user += f"\n\n【原声摘录·只作理解上下文，不得引用】\n{audio_context.strip()}"
    answer = client.chat_json(_SYSTEM_PROMPT, user, temperature=0.2)
    if not isinstance(answer, dict):
        raise ValueError("复述测试输出不是 JSON 对象")
    retell = str(answer.get("retell") or "").strip()
    raw_answers = answer.get("answers")
    answers = {
        key: str(raw_answers.get(key) or "").strip() for key in _ANSWER_KEYS
    } if isinstance(raw_answers, dict) else {key: "" for key in _ANSWER_KEYS}

    narration_norm = _norm(narration)
    raw_confusions = answer.get("confusions")
    confusions: list[dict[str, str]] = []
    ungrounded: list[dict[str, str]] = []
    for item in (raw_confusions or []):
        if not isinstance(item, dict):
            continue
        entry = {
            "quote": str(item.get("quote") or "")[:120],
            "issue": str(item.get("issue") or "unclear"),
            "note": str(item.get("note") or "")[:120],
        }
        (confusions if _grounded(entry["quote"], narration_norm) else ungrounded).append(entry)

    goal_gap = str(answer.get("goal_gap") or "").strip()[:120]
    suspense_gap = str(answer.get("suspense_gap") or "").strip()[:120]
    if not answers["goal"] and not _grounded(goal_gap, narration_norm):
        goal_gap = ""
    if not answers["unresolved"] and not _grounded(suspense_gap, narration_norm):
        suspense_gap = ""
    if answers["goal"]:
        goal_gap = ""
    if answers["unresolved"]:
        suspense_gap = ""

    reasons: list[str] = []
    if answers["protagonist"] in _EMPTY_ANSWERS:
        reasons.append("主角不明")
    if answers["goal"] in _EMPTY_ANSWERS:
        reasons.append("主角目标不明")
    if answers["unresolved"] in _EMPTY_ANSWERS:
        reasons.append("结尾处境与悬念不明")
    if len(confusions) >= _FAIL_CONFUSIONS:
        reasons.append(f"卡点达 {len(confusions)} 处")

    # 层次两项只留痕、不进 verdict（2026-12-08 业主：「语义和层次更重要」）。
    # 进 verdict 会让「节奏平」变成全线挂掉——层次是改进方向，不是出片门槛；
    # 但重写循环要能用它，所以照 confusions 的规矩做原句接地。
    raw_progression = answer.get("progression")
    flat: list[dict[str, str]] = []
    spoiler = ""
    if isinstance(raw_progression, dict):
        for item in raw_progression.get("flat") or []:
            if not isinstance(item, dict):
                continue
            entry = {
                "quote": str(item.get("quote") or "")[:120],
                "note": str(item.get("note") or "")[:120],
            }
            if _grounded(entry["quote"], narration_norm):
                flat.append(entry)
        spoiler = str(raw_progression.get("spoiler") or "").strip()[:120]
        if not _grounded(spoiler, narration_norm):
            spoiler = ""

    return RetellReport(
        retell=retell,
        answers=answers,
        confusions=confusions,
        ungrounded=ungrounded,
        passed=not reasons,
        reasons=reasons,
        goal_gap=goal_gap,
        suspense_gap=suspense_gap,
        flat=flat,
        spoiler=spoiler,
    )
