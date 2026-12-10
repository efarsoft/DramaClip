"""B7：长文本 TTS 切分（纯函数，无 IO）。

切分优先级：句末标点（。！？；.!?;）→ 子句（，、,:）→ 空白 → 硬切。
逐层只在「上一层的原子块仍超上限」时启用，任何一层都不丢字：
``"".join(chunks) == text`` 恒成立（调用方按序拼接即还原原文）。

引号不断开：切点不落在「。」中间（标点后紧跟闭合引号就不在那儿切），装箱后
再做一次边界归位——块首的闭合引号并回前块、块尾的起始引号挪到后块。一片
「」」孤零零开头会被 TTS 当成一块独立文本推理，听感是怪停顿，也可能把引号
念出来（2026-12-09 核对现存 91 段文案，实有 5 处）。

字符上限（依据）：
  · latin 500 —— 云端 TTS（edge-tts 单请求）与本地引擎单段的舒适区；
    超过后 edge 服务端会自行再切，质量与超时都不可控。
  · CJK 200 = 500 / 2.5 —— 中文信息密度约为拉丁字母的 2.5 倍
    （同秒数语音承载的字符数），等时长口径下上限同比例缩。
  · CJK 占比 ≥ 30% 即按 CJK 上限：混排文本里中文句读决定韵律，
    按 latin 上限切会把中文段切得过粗。

**不做中文数字归一化**：IndexTTS worker 上游 ``infer(text_normalization=True)``
（隔离 venv 实测签名）自己做归一化，split 层再做一遍会双重转换；参考文本
（克隆场景）与合成文本走同一条 worker 路径，天然同步。

空 chunk 必须丢弃并计数（``SplitResult.dropped_empty``）：调用方拿计数做诚实
报告，而不是对着空串调引擎（空文案在真引擎上是异常，见 tts.preview 的守卫）。
"""

from __future__ import annotations

import re
from typing import NamedTuple

#: 拉丁文本单块字符上限（依据见模块 docstring）
LATIN_MAX_CHARS = 500
#: CJK 文本单块字符上限 = LATIN_MAX_CHARS / 2.5
CJK_MAX_CHARS = 200
#: CJK 占比达到该值即按 CJK 上限切
_CJK_RATIO = 0.30

_SENTENCE_END = "。！？；.!?;"
_CLAUSE_END = "，、,:"
#: 闭合引号/括号：句末标点在引号内时（「……。」），切点必须让闭合符留在前块。
#: 否则「」」被甩到下一块开头，TTS 单独推理一个无主右引号——2026-12-09 核对
#: 91 段现存文案，这种孤立引号有 5 处（「脏钱。」/「凑不够。」/「做了什么。」）。
_CLOSE_QUOTES = "」』”’）)】》"
#: 起始引号/括号：落在块尾同样是半个括号，归位时一并挪到后块。
_OPEN_QUOTES = "「『“‘（(【《"
#: 成对符号表：装箱时用它判断「并上去会不会把别人的引语劈成两半」。
_PAIRS = (
    ("「", "」"),
    ("『", "』"),
    ("“", "”"),
    ("（", "）"),
    ("(", ")"),
    ("【", "】"),
    ("《", "》"),
)

# 句末切分：标点后断开，标点归属前块（lookbehind 不消费字符，join 可还原）。
# 不在标点处改判引号归属——那会把整句顶到硬切层（实测 3 段断在词中间），
# 引号统一交给装箱后的 _rebalance_quotes 搬一个字符，代价只有边界块多 1 字。
# 句末切分：`。」` 这种「句末标点 + 闭合引号」整体算句末，切点在引号之后
# （切在 `。` 后面会把 `」` 甩到下一句开头，引语就被劈成两半）；其余句末标点
# 照常在标点后切。lookbehind 不消费字符，join 可还原原文。
_SENTENCE_RE = re.compile(
    f"(?<=[{re.escape(_SENTENCE_END)}][{re.escape(_CLOSE_QUOTES)}])"
    f"|(?<=[{re.escape(_SENTENCE_END)}])(?![{re.escape(_CLOSE_QUOTES)}])"
)
_CLAUSE_RE = re.compile(f"(?<=[{re.escape(_CLAUSE_END)}])")
#: 引语边界：只在「冒号紧跟起始引号」处切。引导语和引语应当各自起头（业主点名：
#: `东湾仔把话撂在她面前：` / `「你弟那两千块钱，靠你洗头到死也凑不够。」` 不能
#: 粘成一块再从引语中间切开）。闭合引号后面**不**设切点——那里多半还是同一句的
#: 谓语（`把「就该在家带孩子」原样扔回他脸上`），在那儿切等于把句子拦腰砍断。
_QUOTE_BREAK_RE = re.compile(r"(?<=[：:])(?=[「『“])")
_WORD_RE = re.compile(r"\S+\s*")


class SplitResult(NamedTuple):
    """切分结果：非空块序列 + 被丢弃的空块数（诚实报告的凭据）。"""

    chunks: list[str]
    dropped_empty: int


def split_long_text(
    text: str,
    *,
    cjk_aware: bool = True,
    max_chars: int | None = None,
    target_chars: int | None = None,
) -> SplitResult:
    """把长文本切成逐块可合成的片段；短文本原样单块返回。

    ``max_chars`` 显式给定则覆盖语言推断的上限（克隆引擎按参考音频预算收紧时用）。
    ``target_chars`` 是装箱软目标（说话节奏），None 表示只受上限约束。
    """
    if not text.strip():
        # 全空白文本就是一个「被丢弃的空块」：不返回 [""]，调用方不该拿空串去合成
        return SplitResult([], 1)
    limit = max_chars if max_chars is not None else _limit_for(text, cjk_aware)
    units = _atomic_units(text, limit, target_chars)
    units = _fold_punct_only(units)
    chunks = _pack(units, limit, target_chars)
    chunks = _rebalance_quotes(chunks)
    kept = [chunk for chunk in chunks if chunk.strip() != ""]
    return SplitResult(kept, len(chunks) - len(kept))


def _limit_for(text: str, cjk_aware: bool) -> int:
    if not cjk_aware:
        return LATIN_MAX_CHARS
    letters = [char for char in text if not char.isspace()]
    if not letters:
        return LATIN_MAX_CHARS
    cjk = sum(1 for char in letters if _is_cjk(char))
    return CJK_MAX_CHARS if cjk / len(letters) >= _CJK_RATIO else LATIN_MAX_CHARS


def _is_cjk(char: str) -> bool:
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK 统一表意文字
        or 0x3400 <= code <= 0x4DBF  # 扩展 A
        or 0x3000 <= code <= 0x303F  # CJK 句读（。、「」）
        or 0xFF00 <= code <= 0xFFEF  # 全角字符（！？：，）
    )


def _atomic_units(text: str, limit: int, target: int | None = None) -> list[str]:
    """级联切到每块 ≤ ceiling：句末 → 引语边界 → 子句 → 空白 → 硬切。

    ``ceiling`` 取软目标（给了 ``target`` 时）——否则 32 字的句子在 60 字上限下
    根本不会被下钻，引导语和引语就粘成一块（业主 2026-12-09 的正解要求它们分开）。
    硬切仍用 ``limit``：那是单块推理时长的底线。

    引语边界排在逗号前：一段带对话的句子超目标时，先让引导语和引语分开，而不是
    先按逗号把「引导语 + 半个引语」粘成一块。join 后与原文逐字相等。
    """
    ceiling = target if target is not None else limit
    units: list[str] = []
    for sentence in _SENTENCE_RE.split(text):
        if sentence == "":
            continue
        if len(sentence) <= ceiling:
            units.append(sentence)
            continue
        for piece in _QUOTE_BREAK_RE.split(sentence):
            if piece == "":
                continue
            if len(piece) <= ceiling:
                units.append(piece)
                continue
            for clause in _CLAUSE_RE.split(piece):
                if clause == "":
                    continue
                if len(clause) <= ceiling:
                    units.append(clause)
                    continue
                units.extend(_split_by_space_or_hard(clause, limit))
    return units


def _split_by_space_or_hard(piece: str, limit: int) -> list[str]:
    words = _WORD_RE.findall(piece)
    units: list[str] = []
    for word in words:
        if len(word) <= limit:
            units.append(word)
        else:
            units.extend(_hard_cut(word, limit))
    return units


def _hard_cut(piece: str, limit: int) -> list[str]:
    return [piece[i : i + limit] for i in range(0, len(piece), limit)]


def _is_punct_only(unit: str) -> bool:
    """纯标点/空白碎块：没有任何字母、数字或表意文字（str.isalnum 对 CJK 汉字为真，
    对「。！？」等标点为假——不用 _is_cjk，那个的区间含全角标点会误判）。"""
    return not any(char.isalnum() for char in unit)


def _fold_punct_only(units: list[str]) -> list[str]:
    """纯标点碎块折回邻块（优先前块，首块折向后块）：独立成块的「！！！」合成出来
    是突兀的空白+爆音，折回才是人耳听到的那句话。折回后允许超 limit——碎块本身
    不可再分，宁可超限也不丢内容。"""
    folded: list[str] = []
    for unit in units:
        if folded and (_is_punct_only(unit) or _is_punct_only(folded[-1])):
            folded[-1] += unit
        else:
            folded.append(unit)
    return folded


def _pack(units: list[str], limit: int, target: int | None = None) -> list[str]:
    """贪心装箱：相邻原子块并到目标长度为止，绝对上限是 ``limit``。

    三条刹车，按优先级：
    1. 硬上限——并上去超 ``limit`` 就不并（单块推理时长的底线）；
    2. 成对符号——前块已经闭合（`东湾仔把话撂在她面前：`），并上来的碎片会把
       一段引语劈成「引导语 + 半个引语」两块，TTS 会当两句来念。这时宁可多一块；
       前块本来就未闭合（引语本身超预算、只能拆）时不再拦；
    3. 软目标——``target`` 是「一句 15–25 字」的说话节奏：凑到这个长度就断，
       不为了少一块把两三个子句粘成一大块（业主 2026-12-09 给的正解：引导语 /
       引语 / 动作 / 条件 各自成块）。``target`` 为 None 时不设软目标。
    """
    ceiling = target if target is not None else limit
    chunks: list[str] = []
    buffer = ""
    for unit in units:
        if not buffer:
            buffer = unit
            continue
        merged = buffer + unit
        if len(merged) > limit:
            chunks.append(buffer)
            buffer = unit
            continue
        if _balanced(buffer) and not _balanced(merged):
            chunks.append(buffer)
            buffer = unit
            continue
        if len(buffer) >= ceiling or (len(merged) > ceiling and _balanced(buffer)):
            chunks.append(buffer)
            buffer = unit
            continue
        buffer = merged
    if buffer:
        chunks.append(buffer)
    return chunks


def _balanced(text: str) -> bool:
    """成对符号是否闭合：块里「多一个」「少一个」都说明它劈开了别人的引语。"""
    return all(text.count(open_) == text.count(close) for open_, close in _PAIRS)


def _rebalance_quotes(chunks: list[str]) -> list[str]:
    """把落在块边界的半个引号挪回它所属的那一侧。

    切点按字符预算算，硬切时可能正好劈开「。」」：闭合符留在下一块开头就是
    一块以「」他…」起头的文本，TTS 会单独推理一个无主右引号（可能是怪停顿，
    也可能被当成内容念出来）。归位只搬边界字符、不动正文，``join`` 仍等于原文；
    搬完后允许边界块超上限一两个字——和 ``_fold_punct_only`` 一样，宁可超限
    也不把一对引号劈开。
    """
    fixed = list(chunks)
    for index in range(len(fixed) - 1):
        left, right = fixed[index], fixed[index + 1]
        while right and right[0] in _CLOSE_QUOTES:
            left += right[0]
            right = right[1:]
        while right and left and left[-1] in _OPEN_QUOTES:
            right = left[-1] + right
            left = left[:-1]
        fixed[index], fixed[index + 1] = left, right
    return fixed
