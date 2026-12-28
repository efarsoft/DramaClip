"""热词挖掘：全剧 OCR 字幕条 → ASR hotwords 表（事前注入，专名错误率的主降手段）。
"""

from __future__ import annotations

import logging
import re
from collections import Counter

from dramaclip.engines.analysis.models import OcrSegment

logger = logging.getLogger(__name__)

_HOTWORD_TOP_N = 10
_MIN_WORD_LEN = 2
_MAX_WORD_LEN = 4
_MIN_COUNT = 3
# 虚词/代词/疑问词做热词有害无益（占 prompt 预算、诱导填充词风格）
_STOPWORDS = frozenset({
    "我们", "你们", "他们", "她们", "自己", "这个", "那个", "这些", "那些",
    "怎么", "什么", "这么", "那样", "就是", "不是", "没有", "已经", "因为",
    "所以", "但是", "如果", "一个", "真是", "今天", "知道", "觉得", "东西",
    "地方", "时间", "出来", "起来", "过来", "这里", "那里",
})


def _is_cjk(word: str) -> bool:
    return all("一" <= ch <= "鿿" for ch in word)


def mine(bars: list[OcrSegment], *, top_n: int = _HOTWORD_TOP_N) -> str:
    """从字幕条挖掘热词表；不足 _MIN_COUNT 次的词不收。返回逗号分隔串。"""
    if not bars:
        return ""
    try:
        import jieba
    except ImportError:
        logger.warning("jieba 未安装，热词挖掘跳过")
        return ""
    counts: Counter[str] = Counter()
    for bar in bars:
        for word in jieba.cut(bar.text):
            word = word.strip()
            if (
                len(word) < _MIN_WORD_LEN
                or len(word) > _MAX_WORD_LEN
                or word in _STOPWORDS
                or not _is_cjk(word)
            ):
                continue
            counts[word] += 1
    qualified = [
        (word, count)
        for word, count in counts.most_common()
        if count >= _MIN_COUNT
    ]
    hotwords = [word for word, _count in qualified[:top_n]]
    if hotwords:
        logger.info("热词表 %d 个：%s", len(hotwords), "、".join(hotwords))
    # 空格分隔：全角逗号分隔会作为 prompt 条件诱导模型高频输出逗号（真机实证 135 个）
    return " ".join(hotwords)


def merge_extra(mined: str, extra_raw: str) -> str:
    """人工热词并入挖掘表：extra 在前（人工点名优先于统计挖掘），去重保序。

    ``extra_raw`` 收 顿号/全角逗号/半角逗号/空格 四种分隔；挖掘表是 OCR 派生的，
    会漏生僻人名也会把 OCR 错字当热词——业主点名是最强信号，永远排最前。
    """
    extras: list[str] = []
    for token in extra_raw.replace("，", " ").replace("、", " ").replace(",", " ").split():
        token = token.strip()
        if token and token not in extras:
            extras.append(token)
    if not extras:
        return mined
    return " ".join(extras + [w for w in mined.split() if w not in extras])


# 剧里喊人的称呼：字幕（OCR）里出现，就等于台词里出现过，可直接当人物表的写法。
# 只收两字及以上——「妈」「爸」是「妈妈」「爸爸」的子串，单字统计会把一个词算两遍。
_APPELLATIONS = (
    "老公", "老婆", "媳妇", "丈夫", "妻子", "儿子", "女儿", "爸爸", "妈妈",
    "哥哥", "姐姐", "弟弟", "妹妹", "叔叔", "阿姨", "爷爷", "奶奶", "外公",
    "外婆", "老板", "总裁", "经理", "嫂子", "姐夫", "妹夫", "婆婆", "公公",
    "岳父", "岳母", "孩子", "宝贝", "医生", "警察", "律师", "老师", "师父",
)

#: 「X的妈」里的 Y 可以是这些单字亲属词——单字不进 _APPELLATIONS（统计会把
#: 「妈妈」算两遍），但「苏小雅的妈」这种指代本身是合法写法。口语里的爹/娘，
#: 以及叔伯舅姑姨婶奶爷等父系/母系称谓同理；owner 仍须在转写中有出处，这里只认关系形状。
_KIN_SINGLE = frozenset(
    {
        "妈", "爸", "爹", "娘", "哥", "姐", "弟", "妹", "儿", "女",
        "妻", "夫", "婆", "公", "叔", "伯", "舅", "姑", "姨", "婶",
        "奶", "爷", "侄", "甥",
    }
)
#: 「谁的谁」：owner 必须有出处，role 必须是称谓。
_POSSESSIVE = re.compile(
    r"^(?P<owner>[\u4e00-\u9fa5]{2,6})的(?P<role>[\u4e00-\u9fa5]{1,3})$"
)

_PREFIX_SEP = ("：", ":")


def _named_prefix(text: str) -> str:
    """字幕条「苏晚：你放开我」里冒号前的人名；不是这个形状就回空串。"""
    for sep in _PREFIX_SEP:
        if sep in text:
            head = text.split(sep, 1)[0].strip()
            if 2 <= len(head) <= 4 and _is_cjk(head):
                return head
            return ""
    return ""


def cast_hints(bars: list[OcrSegment], *, top_n: int = 8) -> list[str]:
    """全剧字幕条 → 人物表候选称呼（OCR 派生的「剧里怎么喊人」）。

    ASR 说话人聚类塌成一簇时转写里只有「角色A」，模型只能自己编「寡妇」「老板」
    这类身份代称，人物表校验一拦就整模式零条。字幕条是逐句台词，里面的人名
    前缀与称呼（老公/妈妈/老板…）是现成的合法称呼——按出现次数取前几个交给
    选题，比让模型猜可靠。
    """
    if not bars:
        return []
    prefix_counts: Counter[str] = Counter()
    term_counts: Counter[str] = Counter()
    for bar in bars:
        text = str(bar.text or "").strip()
        if not text:
            continue
        prefix = _named_prefix(text)
        if prefix:
            prefix_counts[prefix] += 1
        for term in _APPELLATIONS:
            if term in text:
                term_counts[term] += 1
    # 冒号前缀是「字幕里写明了谁在说」，比称呼更强，排前面。
    ordered = [word for word, count in prefix_counts.most_common() if count >= 2]
    ordered += [
        word
        for word, count in term_counts.most_common()
        if count >= 2 and word not in ordered
    ]
    hints = ordered[:top_n]
    if hints:
        logger.info("人物表候选称呼 %d 个：%s", len(hints), "、".join(hints))
    return hints


def appellation_terms() -> tuple[str, ...]:
    """已知亲属/身份称谓表（只读）。"""
    return _APPELLATIONS


def is_appellation(name: str) -> bool:
    """整词就是「剧里对人的叫法」（岳母、婆婆、老板…），不是被编出来的名字。

    这类词的身份是关系/职业，不可能是凭空造的人名；它合不合法不取决于字幕里
    出现几次（考核出现次数的代价是：剧里喊「妈」、人物表写「岳母」就被判成
    起新名，整条角度作废）。
    """
    text = str(name or "").strip()
    return text in _APPELLATIONS


def appellation_owner(name: str) -> str | None:
    """「苏小雅的妈」→ ``'苏小雅'``；不是「X的称谓」形状就回 None。

    owner 本身必须有出处（由调用方对照转写核对），这一层只解析形状。
    """
    match = _POSSESSIVE.match(str(name or "").strip())
    if match is None:
        return None
    role = match.group("role")
    if role in _APPELLATIONS or role in _KIN_SINGLE:
        return match.group("owner")
    return None


# ---- 本集「剧里怎么喊人」：单集台词的称呼表（F4）----------------------
#
# 为什么需要它：转写里的说话人只有「角色A/B/C」（声纹聚类），填词模型没有任何
# 合法称呼可用，只能自己编「寡妇」「老板」，或者干脆写「角色A」——审查器
# COPY_SPEAKER_RESOLVE 就是抓这个的。而台词本身天天在喊人：「大哥：洗头不？」
# 「老公，我们怎么办」。这些词是剧里现成的叫法，抄出来交给填词，比让模型猜准。
#
# 刻意**不做**「谁是谁」的对应：真机 1223 段里，同一个标签的台词能冒出三个不同的
# 呼语（大哥/老板/先生），说明是聚簇把别人的台词并了进来，按前缀指认说话人必错。
# 这里只给词表，不给归属——归属由读台词的模型自己判断。

#: 冒号前出现这些词不算称呼（代词、虚词、口头语）。
_TEXT_STOP = frozenset(
    {
        "你们", "我们", "他们", "她们", "大家", "自己", "别人", "这个", "那个",
        "什么", "怎么", "为什么", "不是", "没有", "知道", "觉得", "告诉", "现在",
        "刚才", "今天", "明天", "昨天", "以后", "以前", "时候", "东西", "事情",
        "不行", "可以", "真的", "就是", "还是", "但是", "因为", "所以", "如果",
        "一个", "两个", "这么", "那么", "多少", "哪里", "这儿", "那儿",
    }
)

#: 一句台词开头的「X：」——烧录字幕与 ASR 都把呼语放在最前面。
_LEAD = re.compile(r"^\s*([\u4e00-\u9fa5]{2,4})\s*[：:]")

_CAST_TOP_N = 6
#: 光在句子里出现（不带冒号）的称呼至少要说这么多次才算本集叫法。
_CAST_TERM_MIN = 2


def speaker_prefix(text: str) -> str | None:
    """台词开头的「称谓/人名：」标签；代词、口头语和非汉字前缀返回 None。

    这只是字幕写明的行首标签，不等于声纹 speaker 归属：同一标签仍可能因 OCR
    误读或剪辑字幕格式而指错，调用方只能作为弱证据，不能直接写 speaker 映射。
    """
    match = _LEAD.match(str(text or "").strip())
    if match is None:
        return None
    head = match.group(1)
    return None if head in _TEXT_STOP else head


def cast_terms(texts: list[str], *, top_n: int = _CAST_TOP_N) -> list[str]:
    """一集台词里「剧里怎么喊人」：冒号前缀优先，其次台词里反复出现的称呼词。

    返回按证据强弱排序的词表（最多 `top_n` 个），**不回答谁是谁**。
    只做纯文本统计，不调模型：一集 60~100 句台词，毫秒级。
    """
    prefix_counts: Counter[str] = Counter()
    term_counts: Counter[str] = Counter()
    for text in texts:
        line = str(text or "").strip()
        if not line:
            continue
        prefix = speaker_prefix(line)
        if prefix is not None:
            prefix_counts[prefix] += 1
        for term in _APPELLATIONS:
            if term in line:
                term_counts[term] += 1
    ordered = [word for word, count in prefix_counts.most_common()]
    ordered += [
        word
        for word, count in term_counts.most_common()
        if count >= _CAST_TERM_MIN and word not in ordered
    ]
    return ordered[:top_n]

