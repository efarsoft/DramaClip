"""转写精炼层：LLM 断句 + 语境校对，合并单次调用（P1 转写质量跃升）。

本地 ASR（paraformer）在 BGM 素材上有三类病：跨停顿并句、句尾串音、同音错字。
声学断句（VAD）被 BGM 骗（停顿里音乐还在响），字幕窗分行被两套时钟骗（字戳是
插值）——**语义断句不受两者影响**：「大明两大蛀虫」是一个短语、「干的第一件事」
是新句开头，这是语言判断。

单次 LLM 调用输出「切好句、修同音错字」的句子数组；**对齐审计护栏（纯代码）**
验证输出不得丢失内容、替换必须拼音同/近音、凭空插入必须有字幕读数佐证——
LLM 的自由度被数学约束在「移动边界 + 同音替换 + 有据补字」内；非法编辑
（丢字/改写句式/凭空造字）由护栏**自动修复**（回退原字/丢弃），合法修正全保留。
护栏拒绝 → 回退 paraformer 原生分段（完整句兜底）+ WARN，不挡分析（分档语义）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace

from pypinyin import lazy_pinyin

from dramaclip.engines.analysis.models import AsrSegment, OcrSegment, WordSpan
from dramaclip.engines.llm_trace import set_prompt_key
from dramaclip.engines.semantic.llm_client import client_for, is_configured

# 句子 bigram 与窗文本的亲和下限：低于即「这窗不是这句台词的画面」——
# 字据特写/花字/道具字的 OCR 条目不得锚走台词（真机 2026-10-20 EP6 实锤）
_WINDOW_AFFINITY_MIN = 0.25
_VOCATIVE_COLON_RE = re.compile(r"^([\u4e00-\u9fa5]{1,4})[：:](?=[\u4e00-\u9fa5])")
_VOCATIVE_LOOKBACK_S = 2.0
_LEXICAL_ADDRESS_RE = re.compile(
    r"^(?:爸爸|妈妈|爷爷|奶奶|外公|外婆|哥哥|姐姐|弟弟|妹妹|叔叔|阿姨|舅舅|舅妈|姑姑|姑父|"
    r"姨父|爸|妈|哥|姐|弟|妹|姓[\u4e00-\u9fa5]的)$"
)

_LOGGER = logging.getLogger(__name__)

# 标点豁免：LLM 添加的标点不进对齐（可读性，无内容风险）
_PUNCT = set("，。！？、：；“”‘’…—，!.?:;\"'()[]{}<>-_/\\ \n\t\r")
_MAX_RETRIES = 1


@dataclass
class RefineOutcome:
    """精炼结果：applied=False 时 segments 为回退的原生分段。"""

    segments: list[AsrSegment]
    applied: bool
    detail: str
    #: 机器可读结果分类：applied/empty/bad_alignment/disabled/failed。
    #: 不含熔断跳过（那是 flow 层在调用前的决策，由指标层单独记 circuit_open）。
    reason: str = ""
    #: 实际发出的 LLM 请求次数（格式/异常重试计入；未配置或坏数据为 0）。
    attempts: int = 0
    #: 最终失败时的低基数错误分类：异常类名，或输出形状不符的 bad_shape。
    error_class: str = ""
    #: 成功路径上对齐护栏自动修复的处数。
    guard_repairs: int = 0


@dataclass
class _Char:
    """字流单元：内容字符 + 时间戳（秒）+ 来源说话人。

    measured=False 表示这个字没有实测字戳，start/end 是按字数在所在分段里估出来的，
    只能当段级时间用。
    """

    char: str
    start: float = 0.0
    end: float = 0.0
    speaker: str | None = None
    measured: bool = True


@dataclass
class _Entry:
    """修复后的内容字：字、句序、时间戳（None = 无原字对应，取相邻有据字）、来源说话人。"""

    char: str
    sent: int
    start: float | None
    end: float | None
    speaker: str | None = None
    measured: bool = True


def _entry(rc: _Char, sent: int, char: str | None = None) -> _Entry:
    return _Entry(char or rc.char, sent, rc.start, rc.end, rc.speaker, rc.measured)


def _pinyin(char: str) -> str:
    """单字拼音（无声调）；无法注音（标点/符号）返回空。"""
    if not char or char in _PUNCT or not char.isalpha():
        return ""
    out = lazy_pinyin(char, errors=lambda x: "")
    return out[0] if out else ""


def _pinyin_compatible(raw: str, new: str) -> bool:
    """拼音护栏：同音（chuán==chuān 类，无声调相等）必过；近音（声母或韵母相同）也过。

    空拼音（标点/符号位）不参与比较，恒过——对齐审计已单独处理删除类。
    """
    py_raw = _pinyin(raw)
    py_new = _pinyin(new)
    if not py_raw or not py_new:
        return True
    if py_raw == py_new:
        return True
    return py_raw[0] == py_new[0] or py_raw[-1] == py_new[-1]


def stream_of(segments: list[AsrSegment]) -> list[_Char] | None:
    """ASR 字流：逐内容字带时间戳。

    OCR 补入的字（source=ocr_fixed，真机：fusion 补「三复」两字）没有实测字戳：
    时间戳置 0，由 _repair 按「OCR 有据补字」保留、_to_segments 按邻字插值补时间。
    整段都没有字戳（转写只给到分段的起止）时，字的时间按字数在分段起止里均分并记为
    非实测——置 0 会让下游把句子起止判成 0。
    词戳与文本字数不符不再判坏数据——补字是融合的正常产物（真机：EP1 精炼跳过即此误判）。
    仅在段文本为空（连文本都没有，无从对齐）时判 None。
    """
    stream: list[_Char] = []
    for seg in segments:
        if not seg.text.strip():
            return None
        pairs: list[tuple[float, float]] = []
        for word in seg.words:
            for _ch in _content(word.word):
                pairs.append((word.start, word.end))
        text_chars = [ch for ch in seg.text if ch not in _PUNCT]
        last: tuple[float, float] | None = None
        for i, ch in enumerate(text_chars):
            measured = True
            if i < len(pairs):
                start, end = pairs[i]
                last = (start, end)
            elif last is not None:
                # 超出词戳的补字：钳到最后一个实测字的结束时刻
                start, end = last
            else:
                width = max(seg.end - seg.start, 0.0) / len(text_chars)
                start, end = seg.start + i * width, seg.start + (i + 1) * width
                measured = False
            stream.append(
                _Char(char=ch, start=start, end=end, speaker=seg.speaker, measured=measured)
            )
    return stream


def _content(text: str) -> str:
    return "".join(ch for ch in text if ch not in _PUNCT)


def _repair(
    raw: list[_Char], sentences: list[str], ocr_text: str
) -> tuple[list[list[_Entry]], int]:
    """对齐修复：非法编辑回退原字/丢弃，合法修正保留——护栏从「拒绝」升级为「自动修复」。

    - 内容删除（原文字被 LLM 丢掉）→ 还原原字（丢话最危险，一律还原）
    - 替换不同音 → 回退原字（防改写句式）
    - 替换同音/近音 → 保留修正
    - 凭空插入（字幕读数无据）→ 丢弃；有据（OCR 读到的字）→ 保留
    - 标点 → 原样保留
    返回：每句的 [(内容字, start|None, end|None)]（None=该字无原字对应，时间取邻字），
    以及回退/丢弃的字数。"""
    import difflib

    raw_content = [c for c in raw if c.char not in _PUNCT]
    tagged: list[tuple[str, int]] = []
    for index, sentence in enumerate(sentences):
        for ch in _content(sentence):
            tagged.append((ch, index))
    matcher = difflib.SequenceMatcher(
        a=[c.char for c in raw_content], b=[t[0] for t in tagged], autojunk=False
    )
    repaired: list[list[_Entry]] = [[] for _ in sentences]
    issues = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(j2 - j1):
                sent = tagged[j1 + k][1]
                repaired[sent].append(_entry(raw_content[i1 + k], sent))
        elif tag == "delete":
            fallback_sent = (
                tagged[j1][1] if j1 < len(tagged) else len(sentences) - 1
            )
            for k in range(i1, i2):
                repaired[fallback_sent].append(_entry(raw_content[k], fallback_sent))
            issues += i2 - i1
        elif tag == "insert":
            for k in range(j1, j2):
                char, sent = tagged[k]
                if char in ocr_text:
                    repaired[sent].append(_Entry(char, sent, None, None))
                else:
                    issues += 1
        elif tag == "replace":
            for k in range(max(i2 - i1, j2 - j1)):
                r = raw_content[i1 + k] if i1 + k < i2 else None
                t = tagged[j1 + k] if j1 + k < j2 else None
                if t is None:
                    if r is not None:
                        repaired[len(sentences) - 1].append(
                            _entry(r, len(sentences) - 1)
                        )
                        issues += 1
                    continue
                if r is None:
                    if t[0] in ocr_text:
                        # 无原字对应的插字（OCR 有据）：来源说话人未知，留 None
                        repaired[t[1]].append(_Entry(t[0], t[1], None, None, None))
                    else:
                        issues += 1
                    continue
                if _pinyin_compatible(r.char, t[0]):
                    repaired[t[1]].append(_entry(r, t[1], t[0]))
                else:
                    repaired[t[1]].append(_entry(r, t[1]))
                    issues += 1
    return repaired, issues


def refine_segments(
    segments: list[AsrSegment],
    *,
    ocr_segments: list[OcrSegment] | None,
    project_name: str,
    hotwords: str,
    settings: dict[str, str],
) -> RefineOutcome:
    """精炼主入口：断句+校对单次调用 → 护栏 → 字幕窗时间映射。失败按分档回退原生分段。

    字幕窗（画面事实）作为输入信息喂给 LLM——原作者的分句节奏对模型可见，
    断句粒度与时间轴自然锚定；LLM 只做它最擅长的：语义断句微调与同音纠错。
    """
    windows = _windows(ocr_segments or [])
    if not segments:
        return RefineOutcome(
            segments=segments, applied=False, detail="无输入段", reason="empty"
        )
    stream = stream_of(segments)
    if stream is None:
        _LOGGER.warning(
            "转写精炼跳过：%d 段的字级戳与文本对不上（坏数据），产物为原生分段",
            len(segments),
        )
        return RefineOutcome(
            segments=segments,
            applied=False,
            detail="字流校验失败",
            reason="bad_alignment",
        )
    if not is_configured(settings):
        return RefineOutcome(
            segments=segments,
            applied=False,
            detail="LLM 未配置",
            reason="disabled",
        )
    client = client_for(settings)

    raw_text = "".join(c.char for c in stream)
    prompt_user = _user_prompt(raw_text, windows, project_name, hotwords)
    system = _SYSTEM_PROMPT

    sentences: list[str] | None = None
    detail = ""
    calls = 0
    error_class = ""
    for attempt in range(_MAX_RETRIES + 1):
        calls += 1
        try:
            set_prompt_key("analysis.transcript_refine")
            data = client.chat_json(system, prompt_user, temperature=0.3)
            parsed = data.get("sentences") if isinstance(data, dict) else None
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed) and parsed:
                sentences = parsed
                break
            error_class = "bad_shape"
            detail = f"输出形状不符（attempt {attempt + 1}）"
        except Exception as exc:  # noqa: BLE001 - LLM 失败分档回退，原样记原因
            error_class = type(exc).__name__
            detail = f"{type(exc).__name__}: {exc}（attempt {attempt + 1}）"
        prompt_user += "\n\n上一次输出不符合 JSON 格式要求，请严格只输出 {\"sentences\": [...]}。"
    if sentences is None:
        _LOGGER.warning("转写精炼跳过：%s；产物为原生分段", detail)
        return RefineOutcome(
            segments=segments,
            applied=False,
            detail=detail,
            reason="failed",
            attempts=calls,
            error_class=error_class,
        )

    ocr_reference = "".join(text for _s, _e, text in windows).replace(" ", "")
    repaired, issues = _repair(stream, sentences, ocr_reference)
    refined = _to_segments(sentences, repaired, windows)
    if issues:
        _LOGGER.warning("转写精炼护栏自动修复 %d 处（回退原字/丢弃无据字）", issues)
    return RefineOutcome(
        segments=refined,
        applied=True,
        detail="ok" if issues == 0 else f"护栏自动修复 {issues} 处",
        reason="applied",
        attempts=calls,
        guard_repairs=issues,
    )


def _windows(ocr_segments: list[OcrSegment]) -> list[tuple[float, float, str]]:
    """字幕窗：相邻同文本条合并为驻留窗——窗=一条字幕的在屏时间与读数。"""
    windows: list[tuple[float, float, str]] = []
    for bar in ocr_segments:
        text = bar.text.strip()
        if not text:
            continue
        compact = _compact_caption(text)
        if windows and _compact_caption(windows[-1][2]) == compact:
            s0, e0, _ = windows[-1]
            windows[-1] = (min(s0, bar.start), max(e0, bar.end), text)
        else:
            windows.append((bar.start, bar.end, text))
    return windows


def _compact_caption(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _vocative_colon_supported(
    prefix: str,
    windows: list[tuple[float, float, str]],
    window_index: int | None,
    start: float,
) -> bool:
    """句首冒号前的短中文是否有同条/相邻人名字幕佐证为呼语。

    短剧硬字幕常把呼语放在同一条开头（“经理我能保证”），也可能单独驻留一帧
    （“陈岩”后接台词窗）。亲属称谓和“姓X的”有固定呼语形态，可直接确认；
    其余前缀没有佐证时不做归一，避免把真正的引语结构改坏。
    """
    if _LEXICAL_ADDRESS_RE.fullmatch(prefix):
        return True
    if (
        window_index is not None
        and 0 <= window_index < len(windows)
        and _compact_caption(windows[window_index][2]).startswith(prefix)
    ):
        return True
    for win_start, win_end, text in windows:
        compact = _compact_caption(text)
        if compact.startswith(prefix) and win_start <= start + 0.8 and win_end >= start - 0.2:
            return True
        if (
            compact == prefix
            and start - _VOCATIVE_LOOKBACK_S <= win_end <= start + 0.2
            and win_start <= win_end
        ):
            return True
    return False


def _normalize_vocative_colon(
    text: str,
    windows: list[tuple[float, float, str]],
    window_index: int | None,
    start: float,
) -> str:
    """把有字幕佐证的句首呼语冒号改成逗号；呼语本身是台词证据，不能当人名条删除。"""
    match = _VOCATIVE_COLON_RE.match(text)
    if match is None:
        return text
    prefix = match.group(1)
    if not _vocative_colon_supported(prefix, windows, window_index, start):
        return text
    return f"{prefix}，{text[match.end():]}"


def _to_segments(
    sentences: list[str],
    repaired: list[list[_Entry]],
    windows: list[tuple[float, float, str]],
) -> list[AsrSegment]:
    """句子 → AsrSegment：文本=修复后内容字按标点模板重排；时间=字幕窗锚定。

    数量不符（LLM 断句数与窗数不一致）时按比例分配窗时间。
    """
    result: list[AsrSegment] = []
    n, w = len(sentences), len(windows)
    # 窗口文字亲和（真机 2026-10-20 EP6）：开头「字据特写+画外音」的 OCR 条目
    # （含「二A10」垃圾条）被当成字幕窗后，比例分配把前 7 句全塞进 1.5 秒窗——
    # 时间戳坍缩、台词被吞。句子必须锚「文字亲和」的窗：念字据的画外音锚字据窗
    # （语义正确），无关台词退回字流实测时间。
    window_texts = [re.sub(r"\s", "", win[2]) for win in windows]

    def _affinity(sentence: str, window_text: str) -> float:
        text = _content(sentence)
        if len(text) < 2 or not window_text:
            return 1.0
        grams = [text[i : i + 2] for i in range(len(text) - 1)]
        return sum(1 for gram in grams if gram in window_text) / len(grams)

    def _best_window(index: int, sentence: str) -> int | None:
        """按序贪心找文字亲和的窗：从句序对应位置起环形探测，亲和达标记用；
        全部窗都不亲和则 None（该句退回字流实测时间，不硬塞假窗）。"""
        start = index * w // n if n else 0
        for offset in range(w):
            candidate = (start + offset) % w
            if _affinity(sentence, window_texts[candidate]) >= _WINDOW_AFFINITY_MIN:
                return candidate
        return None

    prev_end = 0.0  # 时序守卫：窗口锚定不得早于前段结束（真机 2026-10-20 复刻：
    # 「皇后/首饰」bigram 让中段句锚到后窗，时间倒跳——亲和必要不充分，单调也必须）
    for index, sentence in enumerate(sentences):
        contents = repaired[index] if index < len(repaired) else []
        template: list[tuple[str, int | None]] = []
        cursor = 0
        for ch in sentence:
            if ch in _PUNCT:
                template.append((ch, None))
            else:
                template.append((ch, cursor))
                cursor += 1
        parts: list[str] = []
        for ch, pos in template:
            if pos is None:
                parts.append(ch)
            elif pos < len(contents):
                parts.append(contents[pos].char)
        # 护栏还原/有据补字超出 LLM 模板槽位的部分尾部续齐（内容完整性优先）
        while cursor < len(contents):
            parts.append(contents[cursor].char)
            cursor += 1
        text = "".join(parts).strip()
        if not text or not _content(text):
            continue
        # 句末标点兜底：LLM 偶发整句裸奔（真机 EP1 开场独白 13 句只带顿号，
        # 2026-10-19）——提示词要求之外的确定性保险，TTS 与字幕都以句读为准。
        # 逗号/顿号收尾替换成句号（「你好，。」是错的），冒号收尾是引语前奏不动。
        if text[-1] in "，、":
            text = text[:-1] + "。"
        elif text[-1] not in "。！？…；：":
            text += "。"
        start_f = contents[0].start if contents and contents[0].start is not None else 0.0
        end_last = contents[-1] if contents else None
        end_f = (end_last.end if end_last.end is not None else start_f) if end_last else start_f
        window_index = _best_window(index, sentence) if w > 0 else None
        if window_index is not None:
            # 带内锚定（2026-10-20 复审修订）：窗必须落在「前段结束 → 下一句实测
            # 起点」的时间带内。越带 = 劫持前后句的时间位置（EP6 复刻：中段句被
            # 「皇后/首饰」bigram 亲和吸到后窗，时序倒跳）。窗与本句字流实测**允许
            # 完全不重叠**——ASR 字戳插值漂移中位 1.98s（07 报告实测），窗才是
            # 金标准；能信的时序边界只有前后句的实测锚点。
            prev_gate = prev_end - 0.3
            nxt = repaired[index + 1] if index + 1 < len(repaired) else []
            next_starts = [e.start for e in nxt if e.start is not None]
            next_gate = (min(next_starts) + 0.3) if next_starts else None
            w_start = windows[window_index][0]
            if w_start < prev_gate or (next_gate is not None and w_start >= next_gate):
                window_index = None  # 越带：退字流实测，宁可漂不可劫持
        if window_index is not None:
            start_f, end_f = windows[window_index][0], windows[window_index][1]
        text = _normalize_vocative_colon(text, windows, window_index, start_f)
        # 说话人归属：句内全部内容字同源才认领；跨说话人的句子留 None（不编造归属）
        distinct_speakers = {e.speaker for e in contents if e.speaker is not None}
        speaker = distinct_speakers.pop() if len(distinct_speakers) == 1 else None
        # 字戳随段重建：有据字取实测时间；LLM 无据插字取相邻有据字线性插值
        # （段边缘钳到段边界）。没有这一步，精炼后段全丢字戳，下游 OCR×ASR
        # 融合永远回落纯 ASR——字幕窗对齐名存实亡（真机 EP1 实测）。
        # 句内一个实测字都没有时不产字戳：估出来的时间不能冒充实测。
        words = (
            _rebuild_words(_measured_only(contents), start_f, end_f)
            if any(e.measured for e in contents)
            else []
        )
        prev_end = max(prev_end, end_f)
        result.append(
            AsrSegment(
                start=round(start_f, 3),
                end=round(end_f, 3),
                text=text,
                speaker=speaker,
                source="llm_refined",
                words=words,
            )
        )
    return result


def _measured_only(contents: list[_Entry]) -> list[_Entry]:
    """估出时间的条目按无据字处理：字戳重建时取相邻实测字插值，不当实测用。"""
    return [
        entry if entry.measured else replace(entry, start=None, end=None) for entry in contents
    ]


def _rebuild_words(
    contents: list[_Entry], start_f: float, end_f: float
) -> list[WordSpan]:
    """条目 → 字戳列表：实测优先；无据插字取相邻实测字线性插值（段边缘钳边界）。

    精炼后段若丢字戳，下游 OCR×ASR 融合永远回落纯 ASR——字幕窗对齐名存实亡
    （真机 EP1 实测：精炼产物无 words 字段，融合整集回落）。无据字是 LLM 插入
    的少数插字，插值误差远小于整段丢戳。
    """
    stamped: list[tuple[int, float, float]] = [
        (
            idx,
            entry.start if entry.start is not None else start_f,
            entry.end if entry.end is not None else start_f,
        )
        for idx, entry in enumerate(contents)
        if entry.start is not None and entry.end is not None
    ]
    if not stamped:
        span = max(end_f - start_f, 0.0)
        step = span / len(contents)
        return [
            WordSpan(
                start=round(start_f + i * step, 3),
                end=round(start_f + (i + 1) * step, 3),
                word=entry.char,
            )
            for i, entry in enumerate(contents)
        ]
    words: list[WordSpan] = []
    for idx, entry in enumerate(contents):
        prev_pairs = [pair for pair in stamped if pair[0] < idx]
        next_pairs = [pair for pair in stamped if pair[0] > idx]
        if (entry.start is not None and entry.end is not None) or not stamped:
            words.append(
                WordSpan(
                    start=round(entry.start, 3) if entry.start is not None else round(start_f, 3),
                    end=round(entry.end, 3) if entry.end is not None else round(start_f, 3),
                    word=entry.char,
                )
            )
            continue
        left_pair = prev_pairs[-1] if prev_pairs else None
        right_pair = next_pairs[0] if next_pairs else None
        if left_pair is not None and right_pair is not None:
            left_idx, left_end = left_pair[0], left_pair[2]
            right_idx, right_start = right_pair[0], right_pair[1]
            slot = max(right_idx - left_idx, 1)
            ratio = (idx - left_idx) / slot
            start = left_end
            end = left_end + (right_start - left_end) * ratio
        elif left_pair is not None:
            start = left_pair[2]
            end = left_pair[2]
        elif right_pair is not None:
            start = right_pair[1]
            end = right_pair[1]
        else:
            start = start_f
            end = start_f
        words.append(
            WordSpan(
                start=round(max(start, 0.0), 3),
                end=round(max(end, start), 3),
                word=entry.char,
            )
        )
    return words


def _user_prompt(
    raw_text: str,
    windows: list[tuple[float, float, str]],
    project_name: str,
    hotwords: str,
) -> str:
    parts = [f"剧名：《{project_name}》"]
    if hotwords.strip():
        parts.append(f"热词（可能涉及的专有名）：{hotwords.strip()}")
    if windows:
        lines = [f"[{s:.1f}-{e:.1f}s] {text}" for s, e, text in windows]
        parts.append(
            "字幕窗（每条字幕的在屏时间与读数——原作者的分句节奏，"
            "你的断句应与此节奏对应；窗内读数仅供纠错参考）：\n" + "\n".join(lines)
        )
    parts.append(f"语音识别字流：\n{raw_text}")
    return "\n".join(parts)


_SYSTEM_PROMPT = (
    "你是短剧转写精炼器。输入是语音识别的连续字流（无标点或标点错乱，"
    "可能漏字、含同音/近音错字，背景有 BGM）。\n"
    "任务只有三个：\n"
    "1. 按语义切成自然的句/短语（短剧解说字幕粒度：一个短语一行）\n"
    "2. 修正明显的同音/近音错字（依据语境、剧名与字幕参考；"
    "例如「传承崇祯」应为「穿成崇祯」、「东昌提督」应为「东厂提督」）\n"
    "3. 补漏字：字流里明显缺字（BGM 盖住、连读吞字）而字幕参考有对应文字时，"
    "按字幕参考补齐——例如字流「一件事」、字幕「干的第一件事」应补成「干的第一件事」。\n"
    '输出 JSON：{"sentences": ["句子1", "句子2", ...]}\n'
    "硬性规则：\n"
    "- 所有句子拼接后必须与输入字流逐字一致，唯一例外是「按字幕参考补齐漏字」——"
    "除此之外禁止增删语句内容、禁止改写句式、禁止总结概括；"
    "拿不准是不是漏字的，宁可不补\n"
    "- 每一句都必须带完整标点：句末用句号/问号/叹号，句内停顿用逗号、顿号；"
    "句首称呼（呼语）后用逗号，只有直接引语前才用冒号，不要输出“姓名：台词”式说话人前缀\n"
    "- 字幕参考是画面叠加的硬字幕，仅供纠错与补漏字参考；它常无标点且分行碎，"
    "标点与断句以口语语义为准，不要模仿字幕的无标点风格；"
    "其中转写字流里没有的内容（补漏字以外）不得搬入\n"
    "- 只输出 JSON，不要多余文字"
)

