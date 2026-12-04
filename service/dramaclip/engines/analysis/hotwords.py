"""热词挖掘：全剧 OCR 字幕条 → ASR hotwords 表（事前注入，专名错误率的主降手段）。
"""

from __future__ import annotations

import logging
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
