"""引号台词接地检查：写稿里用引号直给的台词必须出自转写原句。

提示词允许把关键台词原样加引号增强真实感，模型有时会在引号里编一句或
把原话改写顺口——TTS 会照念，观众却会把它当成原片台词。
本模块只做确定性比对：抽出引号内文本、去掉标点空白后核对是否为全量
转写的子串；不判断说话人归属，也不比对时间窗。
"""

from __future__ import annotations

import re
from typing import Any

from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS as _RULES
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

# 每种成对引号独立扫描；嵌套时外壳含引号字符被跳过，交给内层候选判定。
_QUOTE_PATTERNS = (
    re.compile(r"“([^“”]+)”"),
    re.compile(r"‘([^‘’]+)’"),
    re.compile(r"「([^「」]+)」"),
    re.compile(r"『([^『』]+)』"),
    re.compile(r'"([^"]+)"'),
)
_INNER_QUOTE_RE = re.compile(r"[“”‘’「」『』\"]")
# 省略号把引文拆成几段（模型用省略号省掉中间内容）；每段都要能对上转写。
_ELLIPSIS_RE = re.compile(r"[…⋯]+|\.{3,}")
# 只留字词数字：标点、空白差异不算改字（转写标点常由融合层补）。
_NON_WORD_RE = re.compile(r"[^\w]")
# 少于四个字的引号多半是强调词或短语，不是台词引用。
_MIN_QUOTE_CHARS = 4
_MAX_REPORTED = 5


def _normalize(text: str) -> str:
    return _NON_WORD_RE.sub("", text)


def _quoted_fragments(text: str) -> list[str]:
    """列出文本里值得核对的引号内容（按首次出现位置排序）。"""
    found: list[tuple[int, str]] = []
    for pattern in _QUOTE_PATTERNS:
        for match in pattern.finditer(text):
            inner = match.group(1)
            if _INNER_QUOTE_RE.search(inner):
                continue
            for part in _ELLIPSIS_RE.split(inner):
                normalized = _normalize(part)
                if len(normalized) >= _MIN_QUOTE_CHARS:
                    found.append((match.start(), normalized))
    found.sort(key=lambda item: item[0])
    return [fragment for _pos, fragment in found]


def quote_grounding_findings(
    segs: list[dict[str, Any]],
    transcript: list[dict[str, Any]] | None,
    hook: str = "",
    cta: str = "",
) -> list[Finding]:
    """引号台词是否逐字出自转写（软 + 需人工）；无转写时不做判定。

    软规则：强调引号、术语引号与概述式引语都可能命中，交人工复核而不拒稿；
    命中的引文随 trace / 方案缺陷带出，位置列出首次出现的字段。
    """
    transcript_text = _normalize(
        "".join(str(seg.get("text") or "") for seg in (transcript or []))
    )
    targets: list[tuple[str, str]] = [("hook", hook or ""), ("cta", cta or "")]
    targets += [(f"segment[{i}]", str(s.get("text") or "")) for i, s in enumerate(segs)]
    hits: list[tuple[str, str]] = []
    seen: set[str] = set()
    if transcript_text:
        for where, text in targets:
            for fragment in _quoted_fragments(text):
                if fragment in transcript_text or fragment in seen:
                    continue
                seen.add(fragment)
                hits.append((where, fragment))
    reported = hits[:_MAX_REPORTED]
    return [
        Finding(
            "FUND_QUOTE_GROUNDED",
            "fund_base",
            _FS("FUND_QUOTE_GROUNDED"),
            not hits,
            "引号直给的台词都能在转写里逐字对上"
            if not hits
            else f"引号里的台词在转写里找不到原句：{reported}"
            "（应逐字引用原台词，或去掉引号改为转述）",
            location=";".join(where for where, _ in reported) if reported else "",
            prompt_quote=_RULES["verbatim_quote"],
            needs_human=bool(hits),
            fix_hint=(
                "对照转写把引号内改回原台词；转写里没有的就去掉引号改转述，不要自编台词"
            )
            if hits
            else "",
        )
    ]
