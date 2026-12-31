"""LLM 编剧：读取带时间戳的台词转写，产出结构化推广解说剧本。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from dramaclip.engines import llm_prompts
from dramaclip.engines.genre_taxonomy import genre_emphasis_block
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key
from dramaclip.engines.narration import audit as A
from dramaclip.engines.narration import mode_vocab
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS
from dramaclip.engines.narration.prompt_rules import assemble as _assemble_rules
from dramaclip.engines.narration.script_evidence import script_context_suffix
from dramaclip.engines.narration.text_repair import repair_narration
from dramaclip.engines.semantic.llm_client import (
    LlmClient,
    LlmResponseFormatError,
    LlmUnavailable,
)
from dramaclip.engines.tts.emotion import normalize_emotion

logger = logging.getLogger(__name__)

# 语速与时长换算已收进 pace.py（单一真相源：提示词教的、选段表给的、门禁算的同源），
# 调用方改从那里引，本模块不再转出口。
_MIN_SEGMENTS = 2  # Pydantic schema 层解析下限，仅拦空稿
# 正文段数下限：只作「防退化」兜底——拦住 1~2 段把整条故事一笔带过的空洞稿，
# 而非按时长凑段。业主优先级为「成品质量/完整度 > 时长」，故不设随集数膨胀的硬门
# （原 12 / 2×集数 会逼短故事复述或整条失败）。下限刻意压低，靠提示词与评分器保
# 完整度而非靠段数凑时长。可由 settings.narration_min_segments 覆盖微调（2~30）。
_MIN_BODY_SEGMENTS = 4
_EPISODE_LINE_CAP = 80
_TOTAL_LINE_CAP = 500
_MIN_LINES_PER_EPISODE = 3  # 集数再多，每集也至少露面的保底线
_MAX_HIGHLIGHTS = 4  # 强拍标注确定性上限：全标 true 就退化成「拍拍都停」
_MAX_ATTEMPTS = 3  # 首次 + 最多 2 次重试：网关抖动与模型手滑都不该一次判死
# 网络类失败（LlmUnavailable）的退避：端点停顿窗口常在分钟级，背靠背重试只会
# 再撞一次（2026-10-06 真机：内心独白变体连续两次读超时整条报废）。格式类失败不退避。
_RETRY_BACKOFF_S = (15.0, 30.0)

# 重试注入的格式强化：原样重问等于期待模型原样再犯一遍。
_FORMAT_REINFORCEMENT = (
    "\n\n【格式强化】上一次输出不是合法 JSON 或结构不符合要求。"
    "请严格按要求只输出 JSON：不要 markdown 围栏、不要任何多余文字；"
    "每个片段必须含 episode/start/end/text，且 0 <= start < end，不得超过该集时间上界。"
)

# 基本功层（永远注入，不交给模型发挥）：平台验证过的解说手艺底线。
# 拆成「通用底座 + 全稿版 / 逐槽版」三张，按调用上下文拼——避免「全稿」规则被注入到
# 「逐槽」场景（模型一次只见一个槽，满足不了全稿级规则，反而变成噪声）。
# 设计纪律：硬禁令只留真正跨上下文成立的；手艺方向标「稀疏用」，禁止每段齐备——
# 真人是有偏科的，每条规则都用满本身就是新的机器特征。

# —— 文风标杆（单一真相源：解说底座与 tools 文案改写共用这一份）——
STYLE_CARD = _assemble_rules(
    """
【文风标杆——写完对照这段的语感，手法就藏在示范里】
妻子把丈夫的药倒进了老鼠洞。没多会儿，老鼠四脚一蹬，没了动静。她这才明白，丈夫的病总不见好，不是命不好——是药里有人动了手脚。下毒的会是谁？她把这句话咽回肚子里，照常烧水做饭，等着那人露出第二回马脚。
手法标签：第一句就砸具体动作或处境，禁从背景设定讲起；人物先身份后名字（「这个煎蛋的男人叫杰夫，退役特种兵」式）；短句动作链推进，却/可/竟/直到做转折；用具体数字不用空洞形容；反派给标签化定性词（渣男/恶婆婆），正面人物给同情式定语（被逼替嫁的女孩）；代称要好记（账房先生/那毒妇式）但绝不编造转写外的真名；关键台词可加引号直给。原声对白开口前垫半句明利害，开口时旁白彻底让开，尾音落定后接半句点后果（不重复台词）；人物数量由故事决断，但{characters_recognizable}。一群配角前后脚出场时用簇介绍一次点完：一句一个、每人只挂一个反差标签（直爽讲义气的/火爆有野心的/最讲忠义的），不在出场处展开——这排标签就是他们后面忠奸反转的对照板。
【现场感对照】剧情梗概：她替儿子顶罪沉海二十年，丈夫买凶杀她，她要复仇。现场口播：寿宴灯火还亮着，她站在满堂宾客面前，指尖发冷。海底二十年不是梦——是丈夫拿几百万两买通海妖，要把她永远埋在归墟。把“发生过什么”改成“此刻正在发生什么”；情绪靠细节，不靠形容词。
【回报落地对照】空反应：他愣住了，全场都安静了。落地收口：她抽回那块玉佩——上面刻的，是她妹妹的名字。把“他愣住了”换成谁得到了什么、谁失去了什么。
"""
)

# —— 通用底座（剧本与填词共用，只放真正跨上下文成立的铁律）——
# 2026-10-13 整体重构：微观句法禁令清单（禁排比/句长交错/连续主语/先否后肯/转折词表等）
# 由「文风标杆示范 + 手法标签」替代——示范对齐语感比禁令清单更接近真实爆款文风；
# 审查器（audit）仍是兜底网。被 audit 引用的规则句子保持原文不动。
_FUND_BASE_TMPL = (
    """
【解说基本功——写每一句时都成立】
交付目标：这是导看全集的推广片，不是剧情摘要、不是观后感。反转的「发生」可以放开头——预告式开场把最高冲突画面放开头正是设计；但反转的谜底与人物结局必须扣在全集里，「为什么/后来呢」不给答案，本片只给一半答案。
真实性（最高优先级）：{no_fabrication}{anchor_from_transcript}——编出来的「具体」比抽象更假，观众一听就出戏。专有名词照转写里的写法，转写没给的宁写「那座山」「京城」，不用你记忆里的山名剧名补齐；转写没点名的人用「那人/她/对方」代称，不许安插转写外身份；转写含明显错字、听不清或断句乱时，只讲画面里能确定的事，宁可少说，不许编圆。
视角：{person_consistent}
语言：口语化说书人视角；禁书面腔、总结腔（「本剧讲述了…」），禁空洞形容词堆砌。一句一口气念得完——以十五到二十五字为宜，超过二十五字就拆成两句；连着几个短句之后允许放一个长句，别写成整齐的短句堆。{metanarrative}（出现即整稿判不合格。）
现场与情绪：{body_sensation_sparse}。数字、设定和名词后面必须接人的代价、感受或选择，不能只堆剧情要素。
人味（写每句都成立）：AI 味本质是话说太满太齐。连接词只承担因果、不承担修饰——「然而/但是/因此」写「结果/哪成想/可」，「随即/顿时」写「转头/紧跟着」，「缓缓/宛如」写「慢慢/像」；这些替代词不许反过来变成新口头禅，「当场/一句话/都以为/殊不知」全稿合计不超过两次。禁工整对仗与排比，长短句交错；禁「不是…而是」式先否后肯；转折只用「结果/谁知/哪成想」。
"""
)
_FUND_BASE = _assemble_rules(_FUND_BASE_TMPL) + STYLE_CARD

# —— 全稿版（仅剧本链路：模型一次看到整条故事线时才成立）——
_FUND_FULL_ONLY_TMPL = (
    """
【全稿手艺（仅剧本链路：你一次看到整条故事线）】
写作姿势：把自己当成昨晚刚看完、正讲给没看过的朋友听的人——详略跟着故事走，钩子从情节里长出来（可谁想到/他不知道的是）。但下面每一条在写每一句时都成立，不是交稿前再补。

【开场（前 3 秒定生死）】
开场前 3 秒即全片最大反差（具体事实，禁空钩）。另一手更狠的：把转写里最冲突的那句台词原样搬来当第一句（加引号），让剧中人自己开口，解说从第二句才接进去——威胁/摊牌/撕破脸比转述有力，日常对话不配这个位置。

【每段结尾】
善用半句钩：段尾停在半拍上——停在具体名词或动作上（「剑落了一半」「身份将出口」），不停在完成句（「她终于决定复仇」）。{line_hook}。让观众带着一个具体问题往下走（她为什么笑/钱去哪了），禁「后续更精彩」式空缺口；悬念切在情绪最高点，未完成的比完成的记得牢。{info_gap_used}，不设配额——硬凑的第三处不如没有；反差尽量写进同一句（「全城最怂的会计，却是黑帮最怕的杀手」），一个句子内部完成对撞。{question_ending_cap}

【四种动作别混用】
揭示（观众获得已有事实）、反转（让计划或关系位置失效）、回报（承诺的爽/甜/痛真正落到可感知结果）、钩子（新的危险或问题让状态继续运动）——只藏住一句话不是钩子，只亮出秘密而没人改变选择不是反转；有效揭示常由「旧事实的新关系」产生，不是突然抛一个更大的秘密；回报要落地：{payoff_land}。

【可信度】
转变的可信度走「压力—选择—代价」三件套：转折点前必有压力积累，选择必付代价，代价引出下一重压力；转变必须从事件里长出来，既意外又可信，禁无事件支撑的硬拗突变（性格说变就变=观众出戏）。

【架构与节奏】
每段只讲一个信息点，段间递进靠内容本身；禁解释主题与动机，让事件自己说话；真实锚点每稿至少三个具体名词（年份/金额/物件）。{info_gain}因果接缝必须能连读，禁止「怎么突然跳到这」；情绪用行动与选择呈现（「她把婚书扔进火里」胜过「她愤怒至极」）；同一事实全稿只讲一遍，后文再提必须带新的后果或升级（「一万三变成了五十一万」）；需要更多段就往下深挖没讲过的东西（对方什么反应/动作先后/数字怎么变/旁观者怎么说），把已讲过的换个说法再讲一遍就是水时长——真机复盘里这条是扣分最勤的一条。正文必须连续故事线（起因→升级→反转→高潮），禁跳跃拼凑；跳时间线给路标（八年前/与此同时）；主轴诉求是全稿唯一路标，每次跳集/换冲突第一句挂回它；最后一段停在最高潮的半拍上（剑落一半/身份将出口），禁把事件讲圆再接 CTA。

【人味（及格线，软）】
允许没说完的半句、允许省略主语，禁每段都收束总结；连续两段不得同一主语或同一句式起手。

【叙事质地（软，稀疏用）】
连续的事件复述不超过三段；{core_motif_cap}

【评分看什么（成稿按六维排序，先顾这三维）】
开头钩子力（25%）：第一句同时立住我站谁与凭什么，满分 9 分档；只有冲突事件没有预期差（纯打脸开场）只算 5 分档。
收尾导看力（25%）：最后一句把「完整版更狠」落在具体悬念上（点名未揭的反转/未出的结果），不做剧情总结。
冲突可懂度（16%）：不看原片也能说清谁和谁、为什么、赌注是什么。

【交稿前自检】
- 每段时间起止真实递增、互不重叠，段数达到要求下限；
- 每个具体数字、专名、称呼都能在转写里找到原样出处；
- 每段结尾留具体悬念，不必都用问号；以问号收尾的段不超过两个；
- 删掉不承载动作或冲突的句子；每个转折点问一句：压力攒够了吗，代价付了吗。
- 首句是不是正在发生的现场，而不是背景复盘？有没有至少一处环境/肢体/刺痛细节？
- 人物有没有一丝矛盾或羁绊？有没有句子只是把前文换序复述？
- CTA 是否承接本段情绪，而不是固定模板？
"""
)
_FUND_FULL_ONLY = _assemble_rules(_FUND_FULL_ONLY_TMPL)
_FUND_SLOT_ONLY = (
    """
【逐槽手艺（仅填词生效）】
这一个槽位只干一件事：完成它的「角色」与「要做的事」，不得答非所问。先说顺，再对齐槽位区间；这段要被配音念出来，念着拗口就重写。相邻槽位要能连读成一条故事线，条尾可留半句钩勾住下一条（稀疏用）；同一事实只在一个槽位讲完，别的槽位再提必须带新的后果或升级。
每槽至少落一个现场细节或人物反应（环境、肢体、刺痛点），不要只交事件摘要。相邻槽不得换序复读同一事实。
开场槽第一句砸具体动作或处境，禁从背景设定讲起、禁「他竟然…」式空钩；以原声对白开场的首个旁白槽是承接桥段——接住原声冲突往下讲，不再叠片头式开场。每槽至多一处情绪落点（「脸上发烫」「攥紧了指节」式——用身体写内心，禁直呼情绪名词），稀疏用，别每槽齐备。
"""
)

FUNDAMENTALS = _FUND_BASE + _FUND_FULL_ONLY  # 向后兼容：剧本链路拿全量
FUNDAMENTALS_SLOT = _FUND_BASE + _FUND_SLOT_ONLY  # 逐槽填词链路

_STRUCTURE_PROMPT_TMPL = (
    """
【身份与边界】
你是这部剧的解说编剧。你看到的只有下面给出的台词转写节选——它可能是每集跨头尾的抽样，不是全集逐字。集外的故事一概不知，也不要补。
你要交付的是导看全集的推广片：讲完，观众要连夜去刷原剧。

【任务】
根据带时间戳的台词转写，输出推广解说剧本 JSON：{"hook": "开场钩子(1-2句)", "segments": [{"episode": 集号整数, "start": 数字秒, "end": 数字秒, "text": "该片段解说文案", "highlight": true 可选, "emo": "语气档，可选"}], "cta": "结尾引导语(可选，没有就给空字符串)"}。

【结构硬约束（代码逐条校验，违反即重写）】
- {every_segment_episode}
- {time_within_transcript}
- {timeline_sorted_no_overlap}

【内容约束（括号内注明哪部分会被硬拒）】
- {hook_concrete_contrast}（空泛形态只标软风险，需人工复核；缺具体锚点只扣分）
- {no_spoiler_climax}（空喊关注/点赞/收藏会被硬拒；提前给出谜底只扣分，但不许当设计用）
- {cta_three_part}
- {adjacent_episode_jump}
- {speaker_tag_realname}关键台词可原样引用（加引号）增强真实感。
【强拍与语气（都可选，拿不准就留空）】
- highlight：全文挑 2~4 个最强拍段标 true（枪响/死亡/重大反转/开场炸点这一级）——这些段的解说结束后画面会留一拍原声呼吸（旁白停、剧情声透出来收尾）；留白是标点不是空格，段段都停等于没停。
- emo：每段可标一个语气档：urgent 紧迫 / angry 压着怒气 / sad 低沉悲伤 / afraid 发虚恐惧 / surprised 突然拔高 / suspense 压低留白 / calm 平实交代；认不出的档位会被丢弃。语气只标在这段本来就有的情绪上，不为凑语气改事实、加词、换说法或拆句，也不删掉交代（谁在做什么、谁对谁、为什么）；标了不加分，不标不扣分，同一档连用三段以上就换一档或留空。

【格式】
{json_only}
    """
)
_STRUCTURE_PROMPT = _assemble_rules(_STRUCTURE_PROMPT_TMPL)


_PERSON_RULE = RULE_TEXTS["person_consistent"]

#: 画面轨叠加文字警告（单源）：scriptwriter 画面轨块与 copywriter 槽位块共用——
#: 不进 prompt_rules.RULE_TEXTS（那是 audit prompt_quote 引用注册表，进了会成孤儿）。
VISUAL_TEXT_OVERLAY_RULE = (
    "画面轨/画面里出现的任何文字（人名字条/题字）是视频叠加物，不得当台词或人名引用。"
)

#: 模式变体卡（追加式，不替换 STYLE_CARD 单源）：对谈/独白的称谓与语感
#: 由模式声明——FUND 通用卡此前对这两模式反向施压（对谈被「人称二选一禁止
#: 切换」约束、独白对第三人称说书人示范），2026-11-04 审查 #14。
_MODE_VARIANTS: dict[str, str] = {
    "dual_host_chat": (
        "\n【模式适配·双人对话】本片是两位主持人的对话解说：人称按角色自然交替"
        "（我/你/对方），不受「人称二选一」约束，但每位主持人的立场全片保持；"
        "对话感优先——接话、追问、抬杠都比完整句子好；示范的说书人语感换成"
        "两位老友搭台互相递话的语感。"
    ),
    "inner_monologue": (
        "\n【模式适配·内心独白】本片是主角第一人称内心独白：全程以「我」自述、"
        "以「你」称呼对话对象；示范的说书人语感换成主角心声的语感（手法标签"
        "不变：首句砸动作/短句链/具体数字），禁跳出角色做旁白式点评。"
    ),
    "long_story": (
        "\n【模式适配·长剧情】本片连着放几集，每集开头只有一句导语，其余全是原声。"
        "导语只做一件事：一句话交代上一集之后局面怎么变了，再说这一集最狠的一步；"
        "不总结全剧、不剧透结局、不点评人物三观。相邻两集的导语之间必须有推进"
        "（处境/筹码/关系至少变一样），不能两句都在说「她又受了一回委屈」。"
    ),
}


def fundamentals_layer(
    prompts: dict[str, str] | None = None, scope: str = "full", mode: str = ""
) -> str:
    """基本功层文本：剧本链路用全稿版，逐槽填词用逐槽版（模型一次只见一个槽，
    注入全稿规则只是噪声）。scope=full→FUNDAMENTALS，slot→FUNDAMENTALS_SLOT。

    mode（批D 模式感知化）：dual_host_chat 的「人称二选一」句替换为对谈豁免、
    追加对话变体卡；inner_monologue 追加独白变体卡——FUND 通用卡不再对这两
    模式反向施压。其余模式无变体（追加缺省空串，行为与旧版逐字节一致）。

    覆盖语义＝「用户真改写过才接管两档」：settings 全量落库后 overrides_from
    会把**默认值**也带上，旧实现把「默认值在场」当覆盖，slot 链永远吃全稿版
    （SLOT 从未生效）——而整份全稿规则灌进单槽上下文正是 docstring 明说要避免
    的噪声源。值≠注册表默认 ⇒ 用户手笔，接管两档（覆盖一张卡两边生效的契约）。"""
    override = (prompts or {}).get("prompt.scriptwriter_fundamentals", "")
    if override and override != llm_prompts.SPEC_BY_KEY["prompt.scriptwriter_fundamentals"].default:
        return override
    base = FUNDAMENTALS if scope == "full" else FUNDAMENTALS_SLOT
    variant = _MODE_VARIANTS.get(mode, "")
    dual_person = False
    if mode:
        try:
            dual_person = mode_vocab.policy_of(mode).dual_person_rule
        except KeyError:
            dual_person = False
    if dual_person and _PERSON_RULE in base:
        base = base.replace(
            _PERSON_RULE,
            "人称按对话角色自然交替（模式卡豁免「二选一」），叙述立场不中途切换。",
        )
    return base + variant


def system_prompt(prompts: dict[str, str] | None = None) -> str:
    """真正发出去的 system = 结构指令 + 基本功层，两层各自可覆盖、各自不吞对方。"""
    overrides = prompts or {}
    structure = overrides.get("prompt.scriptwriter_system") or _STRUCTURE_PROMPT
    return structure + fundamentals_layer(overrides)


class ScriptSegment(BaseModel):
    """剧本片段：源视频区间 + 对应解说文案（跨集时 episode 为集号）。

    ``highlight`` 标记强拍句（v0.2.6 W8）：铺轴时它的窗尾追加一段原声呼吸窗
    （留白透原声——留白是标点不是空格，只在强拍停弱拍不停）。默认 False：
    剧本链与旧数据零影响。

    ``emo`` 是模型**可选**标的语气档（2026-12-09 收编进 0.2.7）：写稿时它就在讲
    这句话，语气是它自己的判断，不是后置工序硬贴的。空串＝平实叙述，是合法答案，
    所以全片不会退化成同一种腔调。非法档位在解析层丢弃，不进 plan。"""

    episode: int = 1
    start: float
    end: float
    text: str
    highlight: bool = False
    emo: str = ""


class Script(BaseModel):
    """解说剧本：钩子 + 正文片段 + 结尾引导。"""

    hook: str = Field(min_length=1)
    segments: list[ScriptSegment] = Field(min_length=_MIN_SEGMENTS)
    cta: str = ""

    @field_validator("hook", "cta")
    @classmethod
    def _cn_numeral_fields(cls, value: str) -> str:
        # 出口单一收口：hook/正文/cta 三个字段的数字中文化在这里一次做完，
        # 不靠提示词遵从率（真机 2,000 斤事故）
        return repair_narration(value)

    @field_validator("segments")
    @classmethod
    def _cn_numeral_segments(cls, segments: list[ScriptSegment]) -> list[ScriptSegment]:
        for segment in segments:
            segment.text = repair_narration(segment.text)
            segment.emo = normalize_emotion(segment.emo)
        return segments
    # 清洗层吃掉的段数（未知集号/越界/重叠/空文案）：随剧本一路带到方案卡，
    # 界面据此说"剧本丢弃 N 段"，不再让方案看起来天生就这么长。
    dropped_segments: int = 0
    highlights_clamped: int = 0  # 超出强拍上限被置 False 的段数（进留痕）


def _require_explicit_episode(raw: Any, durations: dict[int, float]) -> None:
    """多集输入下缺 episode 等于把别的集的段落悄悄塞回第 1 集：宁可重试也不猜。"""
    if len(durations) < 2:
        return
    segments = raw.get("segments") if isinstance(raw, dict) else None
    if not isinstance(segments, list):
        return
    for segment in segments:
        if isinstance(segment, dict) and "episode" not in segment:
            raise ValueError(
                f"剧本片段缺 episode 集号（{segment.get('start', '?')}s 起那段）："
                "多集输入下无法安全归位"
            )


def _sanitize_episodes(raw: Any, durations: dict[int, float]) -> tuple[Script | None, int]:
    """跨集剧本清洗：未知集号丢弃、逐集去重叠、集内时间越界裁剪、最少段数。

    返回 (剧本, 钳制段数)：钳制是悄悄改数（负起点抬到 0、超长尾裁到集时长、
    重叠段起点后移），段数进留痕才能对上「剧本为什么变短了」这笔账。
    集时长缺失（<=0）等于没有上界可钳：只去重叠不裁尾，宁可放过也不整批丢光。

    **跨集叙事序是母题结构卡的落地机制**（先扬后揭＝开场挂后集画面），清洗不得
    重排跨集顺序——早先按 (集号,起点) 全局排序，把模型铺好的非线序静默塌回顺叙，
    非线序骨架的母题卡全部失效而方案卡仍显示对应徽标。推挤游标按集分键，只需要
    **集内**有序：先按集分组、组内按起点排序做钳制，再按模型原始序输出；同集段
    若被模型排乱（违规 prompt 的时间序承诺），交给 audit 的 STRUCT_NON_OVERLAP
    硬规则按输出序判，不在这里偷偷救。
    """
    script = Script.model_validate(raw)
    indexed = list(enumerate(script.segments))
    per_episode: dict[int, list[tuple[int, ScriptSegment]]] = {}
    for index, segment in indexed:
        if segment.episode in durations:
            per_episode.setdefault(segment.episode, []).append((index, segment))
    clamped = 0
    updated_by_index: dict[int, dict[str, Any]] = {}
    for episode, items in per_episode.items():
        cursor = 0.0
        duration = durations[episode]
        for index, segment in sorted(items, key=lambda pair: pair[1].start):
            start = max(segment.start, cursor)
            end = min(segment.end, duration) if duration > 0 else segment.end
            text = segment.text.strip()
            if end - start < 0.5 or text == "":
                continue
            updated = {"start": round(start, 2), "end": round(end, 2), "text": text}
            if updated["start"] != segment.start or updated["end"] != segment.end:
                clamped += 1
                logger.info(
                    "剧本段钳制：第%d集 %s-%ss → %s-%ss",
                    segment.episode,
                    segment.start,
                    segment.end,
                    updated["start"],
                    updated["end"],
                )
            updated_by_index[index] = updated
            cursor = end
    kept = [
        segment.model_copy(update=updated_by_index[index])
        for index, segment in indexed
        if index in updated_by_index
    ]
    if len(kept) < _MIN_SEGMENTS:
        return None, clamped
    flagged = [index for index, segment in enumerate(kept) if segment.highlight]
    over = flagged[_MAX_HIGHLIGHTS:]
    for index in over:
        kept[index] = kept[index].model_copy(update={"highlight": False})
    if over:
        logger.info("剧本强拍标注钳制：%d 段超出上限 %d", len(over), _MAX_HIGHLIGHTS)
    dropped = len(script.segments) - len(kept)
    return (
        script.model_copy(update={
            "segments": kept, "dropped_segments": dropped, "highlights_clamped": len(over),
        }),
        clamped,
    )


def clock(seconds: float) -> str:
    """秒 → MM:SS（转写展示用）：公开给 copywriter 复用，别再各抄一份。"""
    minutes, secs = divmod(max(int(seconds), 0), 60)
    return f"{minutes:02d}:{secs:02d}"


def transcript_sampling_quota(
    episode_count: int, *, total_cap: int = _TOTAL_LINE_CAP,
    episode_cap: int = _EPISODE_LINE_CAP, min_lines_per_episode: int = _MIN_LINES_PER_EPISODE,
) -> int:
    """跨集转写的每集摘录配额；紧凑模式可把保底线降到 1。"""
    if episode_count <= 0:
        return 0
    return min(max(total_cap // episode_count, min_lines_per_episode), episode_cap)


def _pick_across(segments: list[dict[str, Any]], quota: int) -> list[dict[str, Any]]:
    """单集内跨头尾均匀取 quota 段（必含首段与尾段）。
    """
    if quota <= 0 or not segments:
        return []
    last = len(segments) - 1
    if last < quota:  # 配额够整集：一段不丢
        return list(segments)
    if quota == 1:
        return [segments[last]]  # 只能留一段时留集尾（钩子）
    indices = sorted({round(i * last / (quota - 1)) for i in range(quota)})
    return [segments[i] for i in indices]


def _transcript_note(
    *,
    episode_count: int,
    total_segments: int,
    quota: int,
    kept: int,
) -> str:
    """向模型交代看到的是配额摘录还是全量逐字；静默取样等于骗模型。"""
    dropped = max(total_segments - kept, 0)
    if dropped == 0:
        return f"\n（共 {episode_count} 集、{total_segments} 段转写，以下即全量逐字。）"
    return (
        f"\n（共 {episode_count} 集、{total_segments} 段转写；受上下文预算限制，"
        f"以下为每集跨头尾均匀摘录约 {quota} 段、合计 {kept} 段，另有约 {dropped} 段未列出。"
        "每集首尾台词均已保留，中间为等距抽样——"
        "请据此判断全剧故事线、以及各集在高潮曲线上的位置。）"
    )


def _episode_bound_note(segments: list[dict[str, Any]], duration: float) -> str:
    """把清洗层真正执行的时间上界告诉模型：藏住上界等于让模型盲写、再整段丢弃。"""
    ceiling = max(float(seg.get("end", 0)) for seg in segments)
    note = f"（本集台词截至 {clock(ceiling)}"
    if duration > 0:
        note += f"，全长 {clock(duration)}"
    return note + "）"


def format_transcript_episodes(
    episode_inputs: list[dict[str, Any]], *, total_cap: int = _TOTAL_LINE_CAP,
    episode_cap: int = _EPISODE_LINE_CAP,
    min_lines_per_episode: int = _MIN_LINES_PER_EPISODE,
) -> str:
    """把多集转写拼成带集号与时间戳的输入块：预算内每集都有代表，绝不按集号头部截断。
    """
    usable = [ep for ep in episode_inputs if ep.get("segments")]
    if not usable:
        return ""
    quota = transcript_sampling_quota(
        len(usable), total_cap=total_cap, episode_cap=episode_cap,
        min_lines_per_episode=min_lines_per_episode,
    )
    lines: list[str] = []
    kept = 0
    for episode in usable:
        all_segments = list(episode["segments"])
        rendered: list[str] = []
        for seg in _pick_across(all_segments, quota):
            text = str(seg.get("text", "")).strip()
            if text == "":
                continue
            span = f"{clock(float(seg.get('start', 0)))}-{clock(float(seg.get('end', 0)))}"
            # 声纹聚类标签（说话人分离开启时才有）：编剧看到的是「谁在说」，
            # 真名化是它的活——业主不看素材，角色名只能由读台词的人（LLM）推断。
            speaker = str(seg.get("speaker") or "").strip()
            prefix = f"[{speaker}] " if speaker else ""
            rendered.append(f"{span} {prefix}{text}")
        if not rendered:  # 一行没进就不留孤立集标题
            continue
        lines.append(f"【第{int(episode['number'])}集】")
        cast = [str(word) for word in episode.get("cast") or () if str(word).strip()]
        if cast:
            lines.append(f"（本集怎么喊人：{'、'.join(cast)}·只给叫法，谁是谁按台词判断）")
        lines.append(_episode_bound_note(all_segments, float(episode.get("duration") or 0.0)))
        lines.extend(rendered)
        kept += len(rendered)
    total_segments = sum(len(ep["segments"]) for ep in usable)
    lines.append(_transcript_note(
        episode_count=len(usable), total_segments=total_segments, quota=quota, kept=kept
    ))
    return "\n".join(lines)


def format_frame_line(frame: dict[str, Any]) -> str:
    """单帧画面实据 → 一行紧凑文本：「2.1s〔视觉9〕中景 宫殿内厅：帝王坐龙椅（庄重）」。

    帧时间=该集相对秒，与台词转写同一时间轴；镜头/场景/人物/动作/情绪逐维拼装，
    缺维跳过。〔视觉N〕=VL 评的 watch_score（1~10 视觉冲击力），有分才出现。
    逐段填词与剧本链的画面实据共用这一格式。
    """
    t_label = f"{float(frame.get('t') or 0.0):.1f}s"
    score = frame.get("watch_score")
    score_tag = ""
    if isinstance(score, (int, float)) and not isinstance(score, bool) and score:
        score_tag = f"〔视觉{round(float(score))}〕"
    body = " ".join(
        str(frame.get(key, "")).strip() for key in ("shot", "scene")
        if str(frame.get(key, "")).strip()
    )
    people = str(frame.get("people", "")).strip()
    if people:
        body += ("：" if body else "") + people
    action = str(frame.get("action", "")).strip()
    if action:
        body += "，" + action
    mood = str(frame.get("mood", "")).strip()
    if mood:
        body += f"（{mood}）"
    return f"{t_label} {score_tag}{body}".strip()


#: 画面轨每集注入上限：VL 每集采 16 帧，全量倾倒会把冲击位稀释成均匀背景
#: 噪声——按 watch_score 取头部，编剧才知道哪几帧最炸。
_VISUAL_TRACK_TOP_K = 8


def format_visual_tracks(episode_inputs: list[dict[str, Any]]) -> str:
    """有画面轨的集各拼一段紧凑画面实据；无画面的集不出现（分档语义，P2c）。

    每集按 watch_score 取 top-K（帧数不足 K 全保留），再按时间回排——锚定
    属性不丢（行序仍是时间序），密度砍半把注意力让给高冲击帧。
    输出行形如「2.1s〔视觉9〕中景 宫殿内厅：帝王坐龙椅，红袍官员侍立（庄重）」。
    """
    blocks: list[str] = []
    for episode in episode_inputs:
        frames = episode.get("visual_track") or []
        if not frames:
            continue
        if len(frames) > _VISUAL_TRACK_TOP_K:
            picked = sorted(
                frames,
                key=lambda frame: float(frame.get("watch_score") or 0),
                reverse=True,
            )[:_VISUAL_TRACK_TOP_K]
            frames = sorted(picked, key=lambda frame: float(frame.get("t") or 0.0))
        lines = [format_frame_line(frame) for frame in frames]
        if lines:
            blocks.append(f"【第{int(episode['number'])}集·画面轨】\n" + "\n".join(lines))
    if not blocks:
        return ""
    return (
        "画面轨（每集视觉冲击力最高的画面实据，时间=该集相对秒，与台词时间轴同源，"
        "〔视觉N〕=冲击力 1~10）：\n"
        + "\n".join(blocks)
        + "\n画面轨用法：写某段的画面描写必须与该段取材区间内的画面轨条目一致——"
        "台词说到的画面在画面轨里有实据；优先把高视觉分的帧安排成段内锚点或开场；"
        "竖屏只装得下一个人一张脸：画面优先落在脸、手、物件上（眼神、泪、攥紧、递出），"
        "大景别（全景/远景）在手机屏上发空，不要拿它撑场面；"
        "无画面轨的集维持纯台词锚定；"
        + VISUAL_TEXT_OVERLAY_RULE
    )


#: 哑段画布（v0.2.5 3.1）：入池最小窗长（同 SCENE_WINDOW_MIN_S 口径，低于两秒
#: 「闪了一下」）与单集注入上限（VL 每集 16 帧，能背书的哑段本就有限，帽防长尾）。
_MUTE_CANVAS_MIN_S = 2.0
_MUTE_CANVAS_TOP_K = 4


def _mute_canvas_spans(
    segments: list[dict[str, Any]], frames: list[dict[str, Any]], duration: float
) -> list[tuple[float, float, float, list[dict[str, Any]]]]:
    """单集「哑段 × watch_score × VL 描述」池（降序）：ASR 台词补集 ∩ 画面轨帧。

    哑段判定与 has_dialogue 同一相交口径取反（台词段补集）；池条目必须有帧在
    区间内——VL 描述是「解说照画面写」的证据，无帧不算候选。外沿取
    max(末台词尾, 末帧时刻, duration)：集尾哑段（常是收束画面）与帧证据都入池，
    证据之外不瞎编。
    """
    parsed_spans = sorted(
        (float(seg.get("start") or 0.0), float(seg.get("end") or 0.0))
        for seg in segments if float(seg.get("end") or 0.0) > float(seg.get("start") or 0.0)
    )
    frame_ts = [float(frame.get("t") or 0.0) for frame in frames]
    horizon = max([*frame_ts, *(end for _s, end in parsed_spans), duration, 0.0])
    runs: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in parsed_spans:
        if start > cursor:
            runs.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < horizon:
        runs.append((cursor, horizon))
    out: list[tuple[float, float, float, list[dict[str, Any]]]] = []
    for start, end in runs:
        if end - start < _MUTE_CANVAS_MIN_S:
            continue
        inside = [frame for frame in frames
                  if start - 1e-6 <= float(frame.get("t") or 0.0) <= end + 1e-6]
        if not inside:
            continue
        score = sum(float(f.get("watch_score") or 5) for f in inside) / len(inside)
        out.append((start, end, score, inside))
    return sorted(out, key=lambda item: (-item[2], item[0]))


def format_mute_canvas(episode_inputs: list[dict[str, Any]]) -> str:
    """无台词高光画面（解说画布）块：哑段池逐集渲染，全剧无候选时整块缺席。

    spec 3.1 的「解说照画面写」入口：这些区间没有台词压着但画面冲击力达标，
    剧本可以把某段的 start/end 直接落在区间边界上——旁白压着纯画面说话。
    帧行复用 format_frame_line（与画面轨同一格式，模型不用学第二套记号）。
    """
    blocks: list[str] = []
    for episode in episode_inputs:
        spans = _mute_canvas_spans(
            list(episode.get("segments") or []), list(episode.get("visual_track") or []),
            float(episode.get("duration") or 0.0),
        )
        if not spans:
            continue
        picked = spans[:_MUTE_CANVAS_TOP_K]
        lines: list[str] = []
        for start, end, score, frames in picked:
            lines.append(f"- {start:.1f}-{end:.1f}s（画面均分 {score:.1f}，无台词）")
            lines.extend(f"    {format_frame_line(frame)}" for frame in frames)
        blocks.append(f"【第{int(episode['number'])}集·无台词画面区间】\n" + "\n".join(lines))
    if not blocks:
        return ""
    return (
        "无台词画面区间（解说画布：区间内没有台词，但画面冲击力达标。可以把某段"
        "的 start/end 直接落在区间边界上——旁白压着纯画面说话，画面里有什么就写"
        "什么，禁止无中生有台词；边界可 ±1s 微调贴镜头切点）：\n"
        + "\n".join(blocks)
    )


def build_script_request(
    episode_inputs: list[dict[str, Any]],
    *,
    project_name: str,
    angle_block: str,
    style_directives: str = "",
    genre: str = "",
    prompts: dict[str, str] | None = None,
) -> tuple[str, str]:
    """纯函数：组装剧本链路的 (system, user) 提示词，不调用 LLM。

    抽出来供审计/回放工具复用，确保「实际发出去的提示词」与生成函数同源——
    改了提示词，这里与 write_script_episodes 拿到的一定是同一份。
    """
    transcript_block = format_transcript_episodes(episode_inputs)
    if not transcript_block:
        raise ValueError("编剧无米下锅：所有集都没有台词转写")
    cross_block = (
        "跨集叙事要求：转写按集分组（每组以「【第N集】」单独一行开头，"
        "下一行给出该集的时间上界），其后每行一条台词，格式为「开始-结束 台词」，"
        "时间为该集内的相对时间。"
        "受上下文预算限制，每组是该集跨头尾的均匀摘录（集首与集尾台词必定保留），"
        "不是该集全量逐字。"
        "1) 片段结构硬约束：episode 逐段必填，start/end 用各集自己的相对秒，"
        "禁止把多集拼成一条连续时间轴；"
        "2) 按剧情逻辑排序：铺垫在前、冲突升级居中、反转/高潮在后，可在不同集之间选取；"
        "3) 同一片段的画面必须取自同一集，同一集内按时间顺序。"
    )
    style_block = f"\n解说风格要求：{style_directives}" if style_directives != "" else ""
    trailing = script_context_suffix(
        episode_inputs, format_visual_tracks(episode_inputs), format_mute_canvas(episode_inputs)
    )
    user_prompt = (
        f"项目：{project_name}\n"
        f"段数随剧情需要而定：每段只承载一个信息点，把关键冲突讲透、反转给足戏份。\n"
        f"绝不为了凑段数复述或编造，也绝不草草收尾；故事短就少写几段，把现有情节讲全即可。\n"
        f"{cross_block}\n"
        f"{angle_block}\n"
        f"台词转写：\n" + transcript_block
        + trailing
        + genre_emphasis_block(genre)
        + f"{style_block}"
    )
    system = system_prompt(prompts)
    return system, user_prompt


def write_script_episodes(
    llm: LlmClient,
    episode_inputs: list[dict[str, Any]],
    *,
    project_name: str,
    angle_block: str,
    style_directives: str = "",
    genre: str = "",
    trace_path: Path | None = None,
    prompts: dict[str, str] | None = None,
    min_segments: int | None = None,
    audit_hard: bool = False,
    prior_texts: list[str] | None = None,
) -> Script:
    """跨集剧本：读多集转写（每集一个「【第N集】」分组），产出带集号的跨集故事剧本。
    """
    durations = {int(ep["number"]): float(ep.get("duration") or 0.0) for ep in episode_inputs}
    system, user_prompt = build_script_request(
        episode_inputs,
        project_name=project_name,
        angle_block=angle_block,
        style_directives=style_directives,
        genre=genre,
        prompts=prompts,
    )
    # 下限只兜底防退化，不按时长凑段；未传时退化为常量下限（业主：质量 > 时长）。
    floor = min_segments if min_segments is not None else _MIN_BODY_SEGMENTS
    attempts: list[dict[str, Any]] = []
    script: Script | None = None
    # 审查用转写（时间上界/互不重叠/编造专名的可验证基准）：直接取自输入摘录
    transcript = [
        {
            "episode": int(episode["number"]),
            "start": float(seg["start"]),
            "end": float(seg["end"]),
            "text": str(seg.get("text") or ""),
        }
        for episode in episode_inputs
        for seg in episode.get("segments") or []
    ]
    set_prompt_key("prompt.scriptwriter_system")
    for attempt in range(_MAX_ATTEMPTS):
        # 重试注入格式强化：原样重问等于期待模型原样再犯
        ask = user_prompt + _FORMAT_REINFORCEMENT if attempt > 0 else user_prompt
        if attempts and attempts[-1].get("audit_quotes"):
            ask += (
                "\n\n上一稿违反了这些硬规则，重写时逐条避免：\n"
                + "\n".join(f"- {q}" for q in attempts[-1]["audit_quotes"])
            )
            details = attempts[-1].get("audit_details") or []
            if details:
                ask += (
                    "\n\n上一稿的具体违例（逐条对照修正，改完按「交稿前自检」过一遍再交）：\n"
                    + "\n".join(f"- {d}" for d in details[:8])
                )
        elif attempts and attempts[-1].get("rejected"):
            tail_note = (
                f"上一次你只写了 {attempts[-1]['rejected']}。"
                "每段只讲一个信息点：宁可段数少，也不要复述或编造凑数；"
                "把关键冲突与反转讲全即可，故事短就按实际情节给段。"
            )
            ask += "\n\n" + tail_note
        raw: Any = None
        try:
            raw = llm.chat_json(system, ask, temperature=0.75)
            _require_explicit_episode(raw, durations)
            script, clamped = _sanitize_episodes(raw, durations)
        except (LlmUnavailable, ValidationError, ValueError, TypeError, KeyError) as exc:
            # 留痕必须带上异常类型：网关挂了与 schema 不合规是两件完全不同的事；
            # 坏响应原文一并留下——只记异常文案，排查时分不清模型到底写了什么。
            attempt_trace: dict[str, Any] = {"error": f"{type(exc).__name__}: {exc}"}
            if raw is not None:
                attempt_trace["raw"] = raw
            attempts.append(attempt_trace)
            # JSON/结构错误（LlmResponseFormatError 是 LlmUnavailable 子类，但端点
            # 可达）退避无意义：下一轮 ask 已带 _FORMAT_REINFORCEMENT，立即重问。
            if (
                not isinstance(exc, LlmResponseFormatError)
                and isinstance(exc, LlmUnavailable)
                and attempt < _MAX_ATTEMPTS - 1
            ):
                # 端点停顿窗口常在分钟级：退避等窗口过去，背靠背重试只会再撞一次
                delay = _RETRY_BACKOFF_S[min(attempt, len(_RETRY_BACKOFF_S) - 1)]
                logger.warning(
                    "LLM 服务类失败，%.0fs 后重试 (%d/%d)", delay, attempt + 1, _MAX_ATTEMPTS
                )
                time.sleep(delay)
            elif isinstance(exc, LlmResponseFormatError):
                logger.info(
                    "剧本第 %d 轮结构化输出失败（%s），带格式强化立即重问",
                    attempt + 1,
                    type(exc).__name__,
                )
            continue
        attempts.append(
            {
                "raw": raw,
                "accepted": script is not None,
                "segments_kept": len(script.segments) if script is not None else 0,
                "segments_dropped": script.dropped_segments if script is not None else 0,
                "segments_clamped": clamped,
                "highlights_clamped": script.highlights_clamped if script is not None else 0,
            }
        )
        last_attempt = attempt == _MAX_ATTEMPTS - 1
        # T0-1 末轮带批注接受：只剩「能解析成稿但偏短/带 hard 审查违例」时，
        # 最后一轮不再丢弃整条方案——保留 script 并把原因记进 accepted_with_notes，
        # 终稿由 script_driver._attach_defects 重审落 plan.defects。
        # 解析/结构异常（上面的 except）与缺集号等根本没有可用 script 的情况仍抛。
        accepted_notes: list[str] = []
        if script is not None and len(script.segments) < floor:
            kept = len(script.segments)
            if last_attempt:
                accepted_notes.append(f"segments_below_floor:{kept}<{floor}")
            else:
                attempts[-1]["rejected"] = f"正文仅 {kept} 段（要求至少 {floor} 段）"
                script = None
        if script is not None and audit_hard:
            report = A.audit_script(
                script, transcript, episode_durations=durations, prior_texts=prior_texts
            )
            hard_fails = [f for f in report.findings if f.severity == "hard" and not f.passed]
            soft_ids = [f.rule_id for f in report.findings if f.severity == "soft" and not f.passed]
            attempts[-1]["audit"] = {
                "hard": [f.rule_id for f in hard_fails],
                "soft": soft_ids,
            }
            if hard_fails:
                # 规则锚定重掷：把 prompt 原句喂回去，而不是让模型猜哪条没过；
                # 再带上逐条违例明细（哪里违了+怎么改）——只喂规则原文，模型每轮
                # 都在盲改同一类错（重掷诊断升级 2026-10-24）。
                attempts[-1]["audit_quotes"] = [f.prompt_quote for f in hard_fails if f.prompt_quote]
                attempts[-1]["audit_details"] = [
                    f"{f.location or '全文'}：{f.message}"
                    + (f"（改法：{f.fix_hint}）" if f.fix_hint else "")
                    for f in hard_fails
                ]
                if last_attempt:
                    accepted_notes.extend(f.rule_id for f in hard_fails)
                else:
                    script = None
        if script is not None:
            if accepted_notes:
                attempts[-1]["accepted_with_notes"] = accepted_notes
            break
    dump_trace(
        trace_path,
        {"system": system, "user": user_prompt, "attempts": attempts},
    )
    if script is None:
        detail = "；".join(
            str(
                item.get("error")
                or (
                    f"硬规则未过：{'、'.join(item['audit']['hard'])}"
                    if item.get("audit", {}).get("hard")
                    else "清洗后片段不足"
                )
            )
            for item in attempts
        )
        raise ValueError(
            f"编剧未产出合法剧本（{len(attempts)} 次尝试）：{detail}"
            + (f"；完整往返见 {trace_path}" if trace_path else "")
        )
    return script

