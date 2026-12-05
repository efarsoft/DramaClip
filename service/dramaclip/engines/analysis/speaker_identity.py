"""跨集说话人身份：声纹对齐 + 从台词取真名（纯函数，不碰库、不碰模型）。

业主裁定（2026-12-05）：**不做人工确认**——名字自动填，填错事后改。
所以这里的取舍是「宁可少猜、不可乱猜」：只有证据够硬才给真名，其余给跨集
统一编号（角色1/角色2…）。统一编号本身就是主要价值：43 集里同一个演员不会再
一会儿角色A、一会儿角色B。
"""

from __future__ import annotations

import re
from typing import Any

import numpy as np

# 同一个人跨集的余弦下限。CAM++ 1.5s 窗在带 BGM 的短剧里同人常见 0.6-0.85，
# 不同人常见 0.2-0.5；取 0.68 偏保守——错并（两个人并成一个）比错分（同一人两个号）
# 更难被发现，也更容易把解说词写错人。
DEFAULT_THRESHOLD = 0.68

# 自报姓名：「我叫石头」「我是苏婉清」「我石头，山东临沂人」（后一句是 ASR 把
# 「我是石头」吃掉「是」的常见形态，短剧自报家门高频）。
_SELF_ID = (
    re.compile(r"我(?:叫|是|名字叫)([\u4e00-\u9fa5]{2,3})"),
    re.compile(r"我([\u4e00-\u9fa5]{2,3})[，,。！？]"),
)

# 被称呼：「石头：你傻不傻」「波子，别听他的」。冒号多是 ASR 把呼语逗号转成的，
# 所以两种标点都认；句首或标点后才算（句中的「石头」可能是别的话题）。
_VOCATIVE = re.compile(r"(?:^|[，,。！？；;：:\s“\"])([\u4e00-\u9fa5]{2,3})[：:，,]")

# 称呼不是名字：这些词被叫一万次也不能当人名用。
_NOT_NAMES = frozenset(
    {
        "大哥", "大姐", "大姐大", "老板", "老板娘", "老师", "师傅", "先生", "小姐",
        "叔叔", "阿姨", "爷爷", "奶奶", "伯伯", "婶婶", "兄弟", "姐妹", "孩子",
        "妈妈", "爸爸", "儿子", "女儿", "老婆", "老公", "媳妇", "丈夫", "妻子",
        "医生", "护士", "警察", "领导", "经理", "主任", "队长", "总裁", "董事长",
        "你们", "我们", "他们", "她们", "大家", "自己", "别人", "这个", "那个",
        "什么", "怎么", "为什么", "不是", "没有", "知道", "觉得", "告诉", "现在",
        "刚才", "今天", "明天", "昨天", "以后", "以前", "时候", "东西", "事情",
        "不行", "可以", "真的", "就是", "还是", "但是", "因为", "所以", "如果",
        "一个", "两个", "这么", "那么", "多少", "哪里", "这儿", "那儿",
    }
)


def align(rows: list[dict[str, Any]], *, threshold: float = DEFAULT_THRESHOLD) -> list[int]:
    """把每集每个角色标签归到跨集的人：返回与输入等长的「人物序号」列表。

    rows 需含 `centroid`（归一化与否均可）、`seconds`、`episode_number`、`label`。
    按 (集号, 标签) 顺序推进，首次出现即分配新序号——序号稳定，重跑同一批数据
    得到同一结果（不依赖调用方顺序）。

    贪心最近邻：与已有人物的**时长加权质心**比余弦，最高者 ≥ threshold 才算同一人。
    单向累积（只把新向量并进人物质心、不反向重排）是为了可解释：号先定的人作锚，
    后来者往他身上靠，重跑不随批次顺序漂移。
    """
    order = sorted(
        range(len(rows)),
        key=lambda index: (int(rows[index]["episode_number"]), str(rows[index]["label"])),
    )
    persons: list[np.ndarray] = []
    weights: list[float] = []
    out = [0] * len(rows)
    for index in order:
        row = rows[index]
        vector = _unit(row["centroid"])
        weight = max(float(row.get("seconds", 1.0)), 1e-3)
        best, best_score = -1, -1.0
        for person, centroid in enumerate(persons):
            score = float(vector @ centroid)
            if score > best_score:
                best, best_score = person, score
        if best >= 0 and best_score >= threshold:
            total = weights[best] + weight
            persons[best] = _unit(
                (persons[best] * weights[best] + vector * weight) / total
            )
            weights[best] = total
            out[index] = best
        else:
            persons.append(vector)
            weights.append(weight)
            out[index] = len(persons) - 1
    return out


def who_is_who(
    rows: list[dict[str, Any]], persons: list[int]
) -> dict[int, dict[str, Any]]:
    """每个人物（序号）的证据汇总：本集标签、集号、台词、说话时长。"""
    summary: dict[int, dict[str, Any]] = {}
    for row, person in zip(rows, persons, strict=True):
        entry = summary.setdefault(
            person,
            {
                "episodes": [],
                "labels": [],
                "texts": [],
                "seconds": 0.0,
            },
        )
        number = int(row["episode_number"])
        if number not in entry["episodes"]:
            entry["episodes"].append(number)
        entry["labels"].append(f"{number}|{row['label']}")
        entry["texts"].extend(str(text) for text in row.get("texts", ()))
        entry["seconds"] += float(row.get("seconds", 0.0))
    return summary


def name_of(texts: list[str], others: list[str]) -> str:
    """一个人物的真名；证据不够就返回空串（调用方给统一编号，不硬猜）。

    证据两条腿：自己说出「我叫/我是 X」算 2 分，被别人叫「X：」算 1 分。
    门槛：自报 ≥2 次，或自报 1 次且被叫 1 次，或被叫 ≥3 次。低于门槛一律不命名
    ——「我看看，」「我知道，」这类句子能骗过单条正则，骗不过门槛。
    """
    own: dict[str, int] = {}
    for text in texts:
        for pattern in _SELF_ID:
            for match in pattern.finditer(text):
                candidate = match.group(1)
                if candidate not in _NOT_NAMES:
                    own[candidate] = own.get(candidate, 0) + 1
    called: dict[str, int] = {}
    for text in others:
        for match in _VOCATIVE.finditer(text):
            candidate = match.group(1)
            if candidate not in _NOT_NAMES:
                called[candidate] = called.get(candidate, 0) + 1
    scored: list[tuple[int, int, str]] = []
    for candidate in set(own) | set(called):
        self_hits = own.get(candidate, 0)
        called_hits = called.get(candidate, 0)
        if not (
            self_hits >= 2
            or (self_hits >= 1 and called_hits >= 1)
            or called_hits >= 3
        ):
            continue
        scored.append((self_hits * 2 + called_hits, self_hits, candidate))
    if not scored:
        return ""
    scored.sort(reverse=True)
    # 并列第一 = 两个名字都能对上这个人，谁都不写
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return ""
    return scored[0][2]


def person_names(rows: list[dict[str, Any]], persons: list[int]) -> dict[int, str]:
    """人物序号 → 名字；没有硬证据的返回空串。"""
    summary = who_is_who(rows, persons)
    out: dict[int, str] = {}
    for person, entry in summary.items():
        # 「别人叫我」的证据 = 其余所有人物的台词
        others = [
            text
            for other, other_entry in summary.items()
            if other != person
            for text in other_entry["texts"]
        ]
        out[person] = name_of(entry["texts"], others)
    return out


def mapping_of(
    rows: list[dict[str, Any]], *, threshold: float = DEFAULT_THRESHOLD
) -> dict[str, str]:
    """设置键 `speaker.mapping` 的自动部分：`{"9|角色A": "石头", "1|角色A": "角色1"}`。

    键带集号是必须的——集内标签跨集不可比；老的无集号键仍保留给人工覆盖用
    （消费端先查带集号的键，查不到再回落到裸标签）。
    """
    persons = align(rows, threshold=threshold)
    names = person_names(rows, persons)
    out: dict[str, str] = {}
    for row, person in zip(rows, persons, strict=True):
        key = f"{int(row['episode_number'])}|{row['label']}"
        out[key] = names.get(person) or f"角色{person + 1}"
    return out


def _unit(vector: Any) -> np.ndarray:
    array = np.asarray(vector, dtype="float32").reshape(-1)
    norm = float(np.linalg.norm(array))
    return array / max(norm, 1e-8)
