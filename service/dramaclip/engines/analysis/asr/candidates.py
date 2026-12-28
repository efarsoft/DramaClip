"""audio.cpp 识别候选的组合编排数据层。

一个候选 = 转写模型 ＋ 伴随模型。请求形状沿用 audio.cpp 统一任务协议
``request_task(family, {"audio", "language", ...})``（见 tools/audiocpp_asr_eval.py），
返回按家族能力分三种：自带分段的、只回全文的、带原生逐字时间的。
这里只做「解析 → 可选分离 → 可选对齐 → 按句切分」的纯函数，网络与模型加载留给引擎。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from dramaclip.engines.analysis.fusion import _marks
from dramaclip.engines.analysis.models import AsrSegment, WordSpan

DIARIZATION_FAMILY = "nemotron_3_diar"

#: 按标点切句时的句末标记；没有标点的家族按停顿切。
_SENTENCE_END = set("。！？；!?;…")
_PAUSE_S = 0.5
#: 半角标点归一成全角：融合层的标点表只认全角，半角会被当成正文内容字。
_FULWIDTH = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；", ".": "。"}
#: 括号里的英文标注是模型给的环境音说明，不是台词。
_TAG_RE = re.compile(r"\[[^\]]*\]")
#: 说话人编号归一成 S01/S02 形态（MOSS 原生就是这样；别的家族是 0/1 或 speaker_0）。
_SPEAKER_RE = re.compile(r"^(?:speaker_)?(\d+)$", re.I)


@dataclass(frozen=True)
class Candidate:
    """一个可选生效的识别候选及其组合配方。"""

    model_id: str
    family: str
    # builtin=转写自带说话人；diarize=要跑 Nemotron 分离
    speakers: str
    # align=用 Qwen3 对齐器补字级时间；native=转写自己给逐字时间
    stamps: str
    # punctuation=文本带标点按标点成句；pause=按 >=0.5s 停顿或换人成句
    split: str
    options: Mapping[str, Any] = field(default_factory=dict)
    # 该家族的热词入参名；None=不支持热词
    hotword: str | None = None
    # native=转写返回自带分段时间；text=只回全文（要先按停顿切音频逐段转写+对齐才有时间）
    segments: str = "native"


CANDIDATES: dict[str, Candidate] = {
    "audiocpp-moss-asr": Candidate(
        model_id="audiocpp-moss-asr",
        family="moss_transcribe_diarize",
        speakers="builtin",
        stamps="align",
        split="pause",
        # MOSS 的 instruct 热词通道未验证是否仍出说话人，沿用旧链路「不支持热词」的诚实口径。
        hotword=None,
    ),
    "audiocpp-vibevoice-asr": Candidate(
        model_id="audiocpp-vibevoice-asr",
        family="vibevoice_asr",
        speakers="builtin",
        stamps="align",
        split="punctuation",
        hotword="context",
    ),
    "audiocpp-qwen3-asr-1.7b": Candidate(
        model_id="audiocpp-qwen3-asr-1.7b",
        family="qwen3_asr",
        speakers="diarize",
        stamps="align",
        split="punctuation",
        segments="text",
    ),
    "audiocpp-qwen3-asr-0.6b": Candidate(
        model_id="audiocpp-qwen3-asr-0.6b",
        family="qwen3_asr",
        speakers="diarize",
        stamps="align",
        split="punctuation",
        segments="text",
    ),
    "audiocpp-cohere-asr": Candidate(
        model_id="audiocpp-cohere-asr",
        family="cohere_asr2",
        speakers="diarize",
        stamps="native",
        split="punctuation",
        options={"return_timestamps": True},
    ),
    "audiocpp-sensevoice-asr": Candidate(
        model_id="audiocpp-sensevoice-asr",
        family="sense_asr",
        speakers="diarize",
        stamps="native",
        split="punctuation",
        # keep_tags 打开才带情绪/事件标签；句尾早约 0.1s 的补偿交给融合层，不在这层伪造时间。
        options={"return_timestamps": True, "keep_tags": True},
    ),
    "audiocpp-whisper-large-v3-turbo": Candidate(
        model_id="audiocpp-whisper-large-v3-turbo",
        family="crisperwhisper",
        speakers="diarize",
        stamps="native",
        split="punctuation",
        # audio.cpp 的 crisperwhisper 家族默认不返回逐词时间；要打开 return_timestamps。
        # intended 输出干净台词（去掉口癖/停顿标注），适合短剧台词理解。
        options={"return_timestamps": True, "transcription_mode": "intended"},
    ),
}


def candidate_for(model_id: str) -> Candidate | None:
    return CANDIDATES.get(model_id)


def _number(item: Mapping[str, Any], key: str, rate: int) -> float:
    """时刻兼容秒与采样点两种返回；读不出按 0 处理，不猜。"""
    sample = item.get(f"{key}_sample")
    if isinstance(sample, (int, float)) and rate > 0:
        return float(sample) / float(rate)
    value = item.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


def _dicts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _clean(text: str) -> str:
    """台词文本归一：去掉环境音标注，半角标点转全角（小数点不动）。"""
    plain = _TAG_RE.sub(" ", text)
    out: list[str] = []
    size = len(plain)
    for index, char in enumerate(plain):
        if char in _FULWIDTH:
            if (
                char == "."
                and 0 < index < size - 1
                and plain[index - 1].isdigit()
                and plain[index + 1].isdigit()
            ):
                out.append(char)
            else:
                out.append(_FULWIDTH[char])
        else:
            out.append(char)
    return "".join(out).strip()


def _text(item: Mapping[str, Any]) -> str:
    return _clean(str(item.get("text") or item.get("transcript") or item.get("content") or ""))


def _letters(text: str) -> list[str]:
    """进对齐的字母数字（全半角归一后）。"""
    return [char for char in unicodedata.normalize("NFKC", text) if char.isalnum()]


def _speaker_name(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if text == "":
        return None
    match = _SPEAKER_RE.match(text)
    if match is not None:
        return f"S{int(match.group(1)) + 1:02d}"
    return text


def _timed_chars(words: list[dict[str, Any]]) -> list[tuple[str, float, float]]:
    """逐词时间摊成逐字时间；一个计时单位含多字时在该时段里均分。"""
    out: list[tuple[str, float, float]] = []
    for item in words:
        chars = _letters(str(item.get("word") or item.get("text") or ""))
        if not chars:
            continue
        start = _number(item, "start", 16000)
        end = max(_number(item, "end", 16000), start)
        step = (end - start) / len(chars)
        out.extend(
            (char, start + index * step, start + (index + 1) * step)
            for index, char in enumerate(chars)
        )
    return out


def _fill(
    spans: list[tuple[float, float] | None], floor: float, ceiling: float
) -> list[tuple[float, float]]:
    """缺时间的字在相邻实测字之间均分；两头的按相邻字时长外推，钳在段落起止内。

    实测字里时长为零的（模型给了空时间）当没测到处理；全部没测到就在段落起止里均分。
    """
    if not spans:
        return []
    filled: list[Any] = list(spans)
    known: list[int] = []
    for index, span in enumerate(spans):
        if span is not None and span[1] > span[0]:
            known.append(index)
    if not known:
        width = max(ceiling - floor, 0.0) / len(spans)
        return [
            (floor + index * width, floor + (index + 1) * width)
            for index in range(len(spans))
        ]
    durations = sorted(filled[index][1] - filled[index][0] for index in known)
    step = durations[len(durations) // 2] or 0.15
    for left, right in zip(known, known[1:], strict=False):
        gap = right - left - 1
        if gap <= 0:
            continue
        begin = filled[left][1]
        piece = max(filled[right][0] - begin, 0.0) / gap
        for offset in range(gap):
            filled[left + 1 + offset] = (
                begin + offset * piece,
                begin + (offset + 1) * piece,
            )
    for index in range(known[0] - 1, -1, -1):
        start = max(floor, filled[index + 1][0] - step)
        filled[index] = (start, filled[index + 1][0])
    for index in range(known[-1] + 1, len(filled)):
        reach = filled[index - 1][1] + step
        if ceiling > floor and ceiling < reach:
            reach = ceiling
        filled[index] = (filled[index - 1][1], max(reach, filled[index - 1][1]))
    out: list[tuple[float, float]] = []
    for span in filled:
        if span is None or span[1] <= span[0]:
            out.append((span[0], span[0] + 0.01) if span is not None else (floor, floor))
        else:
            out.append((span[0], span[1]))
    return out


def _spans(
    text: str,
    words: list[dict[str, Any]],
    *,
    floor: float = 0.0,
    ceiling: float = 0.0,
) -> list[WordSpan]:
    """把原生逐字时间贴回段文本的每个内容字；对不上的字按相邻实测时间插值。

    返回的 words 与 ``_marks(text)`` 的内容字一一对应（融合按这个数校验）。
    """
    timed = _timed_chars(words)
    if not timed:
        return []
    content = _marks(text)
    letters = "".join("".join(_letters(char)) for char, _punct in content)
    if not letters:
        return []
    timed_text = "".join(item[0] for item in timed)
    letter_spans: list[tuple[float, float] | None] = [None] * len(letters)
    matcher = difflib.SequenceMatcher(None, letters, timed_text, autojunk=False)
    for tag, i1, i2, j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                letter_spans[i1 + offset] = (timed[j1 + offset][1], timed[j1 + offset][2])
    top = max((item[1] for item in timed), default=0.0)
    bottom = min((item[1] for item in timed), default=0.0)
    low = floor if floor < top else bottom
    high = ceiling if ceiling > floor else top
    filled = _fill(letter_spans, low, high)
    out: list[WordSpan] = []
    cursor = 0
    for char, _punct in content:
        size = len(_letters(char))
        if size == 0:
            clamp = out[-1].end if out else filled[0][0]
            out.append(WordSpan(start=round(clamp, 3), end=round(clamp, 3), word=char))
            continue
        piece = filled[cursor : cursor + size]
        cursor += size
        first, last = piece[0][0], piece[-1][1]
        out.append(WordSpan(start=round(first, 3), end=round(last, 3), word=char))
    return out


def _turn(item: Mapping[str, Any], rate: int) -> tuple[float, float, str | None]:
    start = _number(item, "start", rate)
    end = max(_number(item, "end", rate), start)
    name = _speaker_name(item.get("speaker_id") or item.get("speaker"))
    return (start, end, name)


def _who_at(start: float, end: float, turns: list[tuple[float, float, str | None]]) -> str | None:
    best: str | None = None
    best_overlap = 0.0
    for turn_start, turn_end, name in turns:
        if name is None:
            continue
        overlap = min(end, turn_end) - max(start, turn_start)
        if overlap > best_overlap:
            best_overlap = overlap
            best = name
    return best


def parse_segments(
    result: Mapping[str, Any], *, sample_rate: int = 16000, diarize: bool = True
) -> list[AsrSegment]:
    """把家族返回摊成分段：优先带时间的分段/轮次，其次全文 + 逐词时间。

    返回自带 ``sample_rate`` 时以它为准（采样点时间是按它折算的）。
    分段没有自带说话人时，按时间重叠从 ``speaker_turns`` 认领。
    """
    rate = int(result.get("sample_rate") or sample_rate or 16000)
    turns = [_turn(item, rate) for item in _dicts(result.get("speaker_turns"))]
    raw = (
        _dicts(result.get("segments"))
        or [item for item in _dicts(result.get("speaker_turns")) if _text(item)]
        or _dicts(result.get("chunks"))
    )
    if not raw:
        text = _text(result)
        if not text:
            return []
        words = _dicts(result.get("words"))
        timed = _timed_chars(words)
        starts = [item[1] for item in timed]
        ends = [item[2] for item in timed]
        floor = min(starts) if starts else 0.0
        ceiling = max(ends) if ends else 0.0
        return [
            AsrSegment(
                start=round(floor, 3),
                end=round(ceiling, 3),
                text=text,
                words=_spans(text, words, floor=floor, ceiling=ceiling),
            )
        ]
    out: list[AsrSegment] = []
    for item in raw:
        text = _text(item)
        if not text:
            continue
        start = _number(item, "start", rate)
        end = max(_number(item, "end", rate), start)
        speaker = None
        if diarize:
            speaker = _speaker_name(
                item.get("speaker_id") or item.get("speker_id") or item.get("speaker")
            )
            if speaker is None and turns:
                speaker = _who_at(start, end, turns)
        item_words = _dicts(item.get("words"))
        out.append(
            AsrSegment(
                start=round(start, 3),
                end=round(end, 3),
                text=text,
                speaker=speaker,
                words=(
                    _spans(text, item_words, floor=start, ceiling=end)
                    if item_words
                    else []
                ),
            )
        )
    return out


def apply_diarization(
    result: Mapping[str, Any], segments: list[AsrSegment], *, sample_rate: int = 16000
) -> list[AsrSegment]:
    """Nemotron 的 speaker_turns 按时间重叠认领到各段；没有轮次时原样返回。"""
    rate = int(result.get("sample_rate") or sample_rate or 16000)
    turns = [
        _turn(item, rate)
        for item in (_dicts(result.get("speaker_turns")) or _dicts(result.get("segments")))
    ]
    turns = [turn for turn in turns if turn[2]]
    if not turns or not segments:
        return segments
    out: list[AsrSegment] = []
    for segment in segments:
        best = max(
            turns,
            key=lambda turn: min(segment.end, turn[1]) - max(segment.start, turn[0]),
            default=None,
        )
        if best is None or min(segment.end, best[1]) - max(segment.start, best[0]) <= 0:
            out.append(segment)
            continue
        out.append(segment.model_copy(update={"speaker": best[2]}))
    return out


def split_sentences(segments: list[AsrSegment], mode: str) -> list[AsrSegment]:
    """按标点或停顿把分段切成句，字级时间随句带走，不重造时间戳。

    标点留在原位上（每个内容字的后随标点跟着它走）；没有字级时间时句子起止取
    原分段的起止（只对齐、没成句的分段在补上字戳后再回填）。
    """
    out: list[AsrSegment] = []
    for segment in segments:
        marks = _marks(segment.text)
        if not marks:
            continue
        spns = segment.words if len(segment.words) == len(marks) else []
        pieces: list[tuple[str, list[WordSpan]]] = []
        buffer = ""
        words: list[WordSpan] = []
        for index, (char, punct) in enumerate(marks):
            span = spns[index] if spns else None
            if (
                mode == "pause"
                and words
                and span is not None
                and span.start - words[-1].end >= _PAUSE_S
            ):
                pieces.append((buffer, words))
                buffer, words = "", []
            buffer += char + punct
            if span is not None:
                words.append(span)
            if mode == "punctuation" and any(mark in _SENTENCE_END for mark in punct):
                pieces.append((buffer, words))
                buffer, words = "", []
        if buffer:
            pieces.append((buffer, words))
        for sentence, piece_words in pieces:
            out.append(
                AsrSegment(
                    start=round(piece_words[0].start if piece_words else segment.start, 3),
                    end=round(piece_words[-1].end if piece_words else segment.end, 3),
                    text=sentence,
                    speaker=segment.speaker,
                    words=list(piece_words),
                )
            )
    return out
