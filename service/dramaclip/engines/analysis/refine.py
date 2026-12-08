"""转写文本精修：用第二通道全文替换句文本，时间轴原样保留。

业主裁定（2026-12-07）：精修**按需触发**，默认链路不跑第二模型。所以这里只做
纯文本对齐——不碰模型（调用在 asr/nano_gguf.py）、不碰库（落库在调用方）。

为什么是字符级而不是句级对齐：两条通道的断句几乎不可能一致（paraformer 按字级
戳 + 0.6s 间隙聚句，Nano 是 VAD 段 + LLM 自由断句），句级匹配率低到不可用。
逐字对齐后再按原段区间回切，才能既保时间轴又换文本。真机实测（《莞城》第 1 集，
753 字）：字符级对齐 97.7%，90 段里 89 段可替换。

三条门禁防幻觉：第二通道偶发整段乱码（真机「你。你就要。Be.真心。」），
不对齐率、段内增幅、段内缩幅做限制，一次幻觉就能污染整集台词。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from dramaclip.engines.analysis.models import AsrSegment

# 全片字符级对齐率下限：低于这个数说明两条通道根本不在说同一件事
# （音轨错位、第二通道加载错模型），整批放弃比逐段瞎换安全。
MIN_ALIGNED = 0.6

# 单段里能映射到原文的字符占比下限：段太短、或落在对齐空洞里，宁可不换。
MIN_COVER = 0.5

# 段文本替换后的长度闸：超过原长的 3 倍像幻觉（模型把旁白也补进来了），
# 低于 0.3 倍像漏句，两头都保留原文。
MAX_GROWTH = 3.0
MIN_SHRINK = 0.3

# 第二通道自带的非语音标记（/sil、<|zh|> 之类）：不进台词。
_NOISE = re.compile(r"/sil|<\|\w+\|>|\[[A-Z]+\]")
# 只留中文、字母、数字做对齐骨架；标点全部剥掉——两条通道标点策略不同。
_SKELETON = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9]")

# 句末标点跟着本段走：按骨架区间回切时「？」「。」落在区间外，不吸收的话
# 每段都会被削掉标点，精修反而把标点全丢了。
_TRAILING = "，,。！？；;：:、…）)”’」』"

# 第二通道的句界（切句用）。两通道断句天然不一致，段边界落在句中间时硬切
# 会切出「洗头还是按摩」→「头还是按摩」这种丢字碎片，所以只认整句。
_SENTENCE_END = "。！？；…!?;"

# 口语标记：原文有、新文本没有，说明被书面化抹掉了（真机「到哪儿」→「到哪」）。
_COLLOQUIAL = "儿嘛啊呀吧呢咯啦呗嘞"

# 脏段特征：主通道偶发幻听/串字符（真机「U0702，0这是。5五百块算定金。」）。
# 这是第二通道唯一被证实有正收益的场景，所以精修默认只碰这些段。
_LATIN = re.compile(r"[A-Za-z]")
# 标点/空白后面单独挂一个数字（真机「0这是。5」里的「。5」）。
# 正常台词「我今年30岁」「第3集」不符合：数字前面不是标点。
_STRAY_DIGIT = re.compile(r"[，。、；：？！\s]\d")


def is_suspect(text: str) -> bool:
    """主通道这一段的文本是否可疑（可能含幻听、串字符、数字错乱）。"""
    return bool(_LATIN.search(text) or _STRAY_DIGIT.search(text))


@dataclass(frozen=True)
class RefineStats:
    """一次精修的可观测结果（日志/接口回显都用它）。"""

    aligned: float
    replaced: int
    total: int
    rejected: int


def _clean(text: str) -> str:
    return _NOISE.sub("", text or "")


def _skeleton(text: str) -> tuple[str, list[int]]:
    """剥标点后的骨架 + 每个骨架字符在原文里的下标（回切时用）。"""
    chars: list[str] = []
    index: list[int] = []
    for pos, char in enumerate(text):
        if not _SKELETON.match(char):
            chars.append(char)
            index.append(pos)
    return "".join(chars), index


def _sentence_spans(hyp_text: str, hyp_index: list[int]) -> set[tuple[int, int]] | None:
    """第二通道的整句骨架区间；全文没有句末标点时返回 None（无从判断，不设限）。"""
    if not any(char in _SENTENCE_END for char in hyp_text):
        return None
    spans: set[tuple[int, int]] = set()
    start = 0
    for index, pos in enumerate(hyp_index):
        nxt = hyp_index[index + 1] if index + 1 < len(hyp_index) else len(hyp_text)
        if any(char in _SENTENCE_END for char in hyp_text[pos + 1:nxt]):
            spans.add((start, index + 1))
            start = index + 1
    if start < len(hyp_index):
        spans.add((start, len(hyp_index)))
    return spans


def align_replace(
    segments: list[AsrSegment],
    hypothesis: str,
    *,
    min_aligned: float = MIN_ALIGNED,
    min_cover: float = MIN_COVER,
    max_growth: float = MAX_GROWTH,
    min_shrink: float = MIN_SHRINK,
    require_sentence: bool = True,
    protect_prefix: bool = True,
    suspect_only: bool = True,
) -> tuple[list[AsrSegment], RefineStats]:
    """把 ``hypothesis``（第二通道全文）按字符对齐切回各段，返回新列表与统计。

    时间、说话人、情绪、字戳一律不动——精修只换 ``text``。任何一段过不了门禁
    就保留原文；全片对齐率不达标就整批原样返回（``replaced=0``）。
    """
    if not segments or not (hypothesis or "").strip():
        return segments, RefineStats(0.0, 0, len(segments), len(segments))

    hyp_text = _clean(hypothesis)
    hyp_skel, hyp_index = _skeleton(hyp_text)
    ref_skel = "".join(_skeleton(seg.text)[0] for seg in segments)
    if not ref_skel or not hyp_skel:
        return segments, RefineStats(0.0, 0, len(segments), len(segments))

    matcher = difflib.SequenceMatcher(None, ref_skel, hyp_skel, autojunk=False)
    forward: dict[int, int] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            forward[block.a + offset] = block.b + offset

    matched = len(forward)
    aligned = matched / len(ref_skel)
    if aligned < min_aligned:
        return segments, RefineStats(aligned, 0, len(segments), len(segments))

    out: list[AsrSegment] = []
    replaced = 0
    rejected = 0
    sentences = _sentence_spans(hyp_text, hyp_index) if require_sentence else None
    cursor = 0
    for seg in segments:
        size = len(_skeleton(seg.text)[0])
        span = range(cursor, cursor + size)
        cursor += size
        hits = [forward[pos] for pos in span if pos in forward]
        cover = len(hits) / size if size else 0.0
        if size == 0 or cover < min_cover:
            out.append(seg)
            rejected += 1
            continue
        lo, hi = min(hits), max(hits) + 1
        # 段边界必须与第二通道的句界对齐：落在句子中间就硬切会丢字
        # （真机「洗头还是按摩？」被切成「头还是按摩」），这种情况保留原文。
        if sentences is not None and (lo, hi) not in sentences:
            out.append(seg)
            rejected += 1
            continue
        # 「大哥：」这类冒号前缀是下游判说话人的输入信号，不能当作错字抹掉。
        if protect_prefix and ("：" in seg.text or ":" in seg.text):
            out.append(seg)
            rejected += 1
            continue
        # 干净段不动：实测第二通道在干净段上会丢儿化音、抹逗号，净收益为负。
        if suspect_only and not is_suspect(seg.text):
            out.append(seg)
            rejected += 1
            continue
        start = hyp_index[lo]
        end = hyp_index[hi - 1] + 1
        # 吸收紧随其后的句末标点（下一段从下一个骨架字符起，不会误吞）。
        while end < len(hyp_text) and hyp_text[end] in _TRAILING:
            end += 1
        new_text = hyp_text[start:end].strip()
        if not new_text:
            out.append(seg)
            rejected += 1
            continue
        old_len = max(len(seg.text), 1)
        ratio = len(new_text) / old_len
        if ratio > max_growth or ratio < min_shrink:
            out.append(seg)
            rejected += 1
            continue
        # 第二通道倾向书面化，会把「到哪儿」「在这儿」抹成「到哪」「在这」。短剧台词
        # 的口语味是产品卖点，原文有口语标记而新文本没有时按退化处理，保留原文。
        if any(char in seg.text for char in _COLLOQUIAL) and not any(
            char in new_text for char in _COLLOQUIAL
        ):
            out.append(seg)
            rejected += 1
            continue
        out.append(seg.model_copy(update={"text": new_text}))
        replaced += 1

    return out, RefineStats(aligned, replaced, len(segments), rejected)
