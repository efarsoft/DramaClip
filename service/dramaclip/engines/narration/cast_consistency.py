"""跨集称谓一致性软检查：剧本里的「姓氏+称谓」写法是否有台词依据。

写稿提示词附上跨集人物与称谓表之后，模型仍可能给同一人物换称或自行起称。
这里只做保守的启发式：抽出剧本中的「姓氏+称谓」写法，与转写原文比对，
并检查同一姓氏在同一稿里是否配了多种称谓。命中只报软建议，交人工复核。
"""

from __future__ import annotations

import re
from typing import Any

from dramaclip.engines.narration.findings import Finding
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS as _RULES
from dramaclip.engines.narration.rule_registry import finding_severity as _FS

#: 常见姓氏首字表；只用于识别「顾总/沈爷」式称谓，宁多收不漏掉常见姓。
_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹"
    "严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳"
    "顾黄林高刘郭罗梁宋唐徐胡谢于董萧程邓傅曾吕卢蔡贾丁薛叶余杜戴夏钟汪田"
    "任姜石姚谭廖熊陆郝白崔康毛邱江史侯邵孟龙段雷汤尹黎常武乔贺赖龚"
)
_TITLE_SUFFIX = (
    "董事长|总裁|总经理|经理|先生|太太|夫人|小姐|少爷|老爷|老板|老师|师傅|姑娘|"
    "公子|殿下|陛下|大人|将军|爷|少|总|董|哥|姐|弟|妹|叔|姨|伯|婶|嫂"
)
_NAME_RE = re.compile(r"([" + _SURNAMES + r"])(?:" + _TITLE_SUFFIX + r")")
#: 女性称谓后缀：同姓同时出现女性称谓与别的称谓，多半是两个人（如顾总与顾太太），
#: 不按同人换称报——软检查宁漏不误报，误报一次就会让复核者不再信后面的提示。
_FEMALE_TITLES = frozenset({"太太", "夫人", "小姐", "姑娘", "姨", "婶", "嫂", "姐", "妹"})


def _spans_genders(titles: set[str]) -> bool:
    female = {title for title in titles if title in _FEMALE_TITLES}
    return bool(female) and len(female) < len(titles)


def _mentions(texts: list[str]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for index, text in enumerate(texts):
        for match in _NAME_RE.finditer(text):
            token = match.group(0)
            spots = found.setdefault(token, [])
            if index not in spots:
                spots.append(index)
    return found


def cast_consistency_findings(
    segs: list[dict[str, Any]], transcript: list[dict[str, Any]]
) -> list[Finding]:
    """检查跨集/全稿称谓写法：转写里没有的称谓，或同一姓氏多种称谓。"""
    texts = [
        str(segment.get("text") or "")
        for segment in segs
        if isinstance(segment, dict)
    ]
    transcript_text = "".join(str(line.get("text") or "") for line in transcript)
    mentions = _mentions(texts)
    unsupported = sorted(name for name in mentions if name not in transcript_text)
    by_surname: dict[str, set[str]] = {}
    for name in mentions:
        by_surname.setdefault(name[0], set()).add(name[1:])
    varied = {
        surname: sorted(titles)
        for surname, titles in by_surname.items()
        if len(titles) > 1 and not _spans_genders(titles)
    }
    passed = not unsupported and not varied
    details: list[str] = []
    if unsupported:
        details.append("转写里查不到这些称谓写法：" + "、".join(unsupported[:5]))
    if varied:
        details.append(
            "同一姓氏出现多种称谓写法："
            + "；".join(
                f"{surname}→{'/'.join(titles)}"
                for surname, titles in sorted(varied.items())[:3]
            )
        )
    message = (
        "未检出称谓漂移或转写外称谓"
        if passed
        else "；".join(details) + "——请对照台词统一为同一种称呼，台词里没有的称谓不要发明"
    )
    return [
        Finding(
            "FUND_CAST_DRIFT", "fund_base", _FS("FUND_CAST_DRIFT"),
            passed,
            message,
            location="segments" if not passed else "",
            prompt_quote=_RULES["characters_recognizable"],
            needs_human=not passed,
        )
    ]
