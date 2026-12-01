"""题材分类（原案 4.4）：LLM 主路 + 关键词降级。

类目、边界、表达重点、默认风格全部来自 ``genre_taxonomy``，本模块只负责「判定」。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.genre_taxonomy import GENRE_SPECS, GENRES
from dramaclip.engines.llm_trace import dump_trace, set_prompt_key
from dramaclip.engines.semantic.llm_client import LlmClient, LlmUnavailable

_SYSTEM_PROMPT = "\n".join(
    [
        "你是短剧发行顾问。为这部短剧判定**主导题材**：只选一个，按主线冲突归类，"
        "不按单个元素归类（穿越/重生/萌宝/马甲这类元素不单独成类）。",
        "判定顺序：",
        "1. 主角的核心欲望是什么：翻身 / 讨还 / 相爱 / 守住家 / 夺权 / 活下来 / 扎根 / "
        "为自己活 / 护住孩子 / 被看见。",
        "2. 阻力主要来自哪里：身份与资源、家族与礼法、超自然力量、罪案、时代、乡土、职场。",
        "3. 仍分不开时，再看有无超自然力量（有→玄幻仙侠）、主角年龄与人生阶段"
        "（40 岁以上且退休/丧偶/隔代→中老年情感）。",
        "题材与边界：",
        *(f"- {spec.name}：{spec.boundary}" for spec in GENRE_SPECS),
        '只返回 JSON：{"genre":"逆袭爽剧"}，不要其他内容。',
    ]
)

_GENRE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "逆袭爽剧": ("逆袭", "翻身", "废物", "赘婿", "扮猪吃虎", "看不起", "崛起", "战神", "神医"),
    "复仇虐渣": ("复仇", "报仇", "血债", "仇人", "讨回", "背叛", "诬陷", "陷害", "清算"),
    "甜宠言情": ("心动", "恋爱", "暗恋", "告白", "撒娇", "吃醋", "闪婚", "先婚后爱", "宠"),
    "总裁豪门": ("总裁", "豪门", "董事长", "继承人", "千金", "马甲", "联姻", "财阀", "集团"),
    "家庭伦理": ("婆婆", "儿媳", "家产", "遗产", "娘家", "赡养", "后妈", "分家", "兄弟"),
    "古装权谋": ("皇上", "娘娘", "本宫", "陛下", "殿下", "圣旨", "王爷", "嫡女", "宫斗", "宅斗"),
    "玄幻仙侠": ("修仙", "仙尊", "灵力", "丹药", "宗门", "渡劫", "法术", "神兽", "血脉", "飞升"),
    "悬疑推理": ("真相", "秘密", "线索", "调查", "凶手", "失踪", "证据", "反转", "卧底"),
    "年代生活": ("年代", "知青", "厂里", "国营", "粮票", "供销社", "筒子楼", "下岗"),
    "乡村种田": ("村里", "种地", "庄稼", "收成", "养猪", "果园", "合作社", "扶贫", "下乡"),
    "女性成长": ("独立", "觉醒", "自我", "离婚", "单亲", "姐妹", "职场歧视", "不结婚"),
    "萌宝亲情": ("宝宝", "萌宝", "孩子", "怀孕", "产检", "亲子", "幼儿园", "带娃"),
    "中老年情感": ("退休", "老伴", "丧偶", "再婚", "养老", "广场舞", "孙子", "夕阳"),
    "都市职场": ("公司", "合同", "项目", "职场", "老板", "升职", "面试", "加班", "同事", "业绩"),
}


def classify(
    asr_text: str,
    client: LlmClient | None,
    *,
    system_prompt: str | None = None,
    trace_path: Path | None = None,
) -> str:
    """题材判定。降级（关键词兜底）不是异常，但必须留下一份能对上账的痕。"""
    text = asr_text[:3000]
    if client is None or not text.strip():
        return _classify_by_keywords(text)
    system = system_prompt or _SYSTEM_PROMPT
    raw: Any = None
    error = ""
    try:
        set_prompt_key("prompt.genre_system")
        raw = client.chat_json(system, text)
    except LlmUnavailable as exc:
        error = f"{type(exc).__name__}: {exc}"
    answer = str(raw.get("genre", "")).strip() if isinstance(raw, dict) else ""
    matched = answer in GENRES
    keyword = _classify_by_keywords(text)
    dump_trace(
        trace_path,
        {
            "engine": "genre",
            "system": system,
            "user": text,
            "raw": raw,
            "error": error,
            "model_genre": answer,
            "matched": matched,
            "degraded": not matched,
            "keyword_genre": keyword,
        },
    )
    return answer if matched else keyword


def _classify_by_keywords(text: str) -> str:
    best_genre, best_hits = "其他", 0
    for genre, words in _GENRE_KEYWORDS.items():
        hits = sum(text.count(word) for word in words)
        if hits > best_hits:
            best_genre, best_hits = genre, hits
    return best_genre if best_hits > 0 else "其他"
