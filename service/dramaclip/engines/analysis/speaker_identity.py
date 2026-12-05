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

# 同一个人跨集的余弦下限。真机（《莞城那条街》①⑨⑫ 集，2026-12-05）实测：
# 分离干净的簇之间不同人 0.49，而**塌成一团的混合簇**与谁都能到 0.80——所以
# 单看阈值一定误并。两道闸一起用：簇纯度低于 MIN_PURITY 的（分离失败）永远不
# 参与跨集合并，剩下的再要求 0.75 以上才认成同一个人。
DEFAULT_THRESHOLD = 0.75

# 簇纯度（句嵌入两两余弦均值）：干净集实测 0.52~0.59，塌掉的集 0.16~0.34。
MIN_PURITY = 0.45

# 少于 3 句的角色没有足够样本证明「这是一个人」，只给编号、不跨集合并。
MIN_SEGMENTS = 3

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


def align(
    rows: list[dict[str, Any]],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    merge_across_episodes: bool = True,
) -> list[int]:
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
    trustworthy: list[bool] = []
    out = [0] * len(rows)
    for index in order:
        row = rows[index]
        vector = _unit(row["centroid"])
        weight = max(float(row.get("seconds", 1.0)), 1e-3)
        best, best_score = -1, -1.0
        if merge_across_episodes and _trustworthy(row):
            for person, centroid in enumerate(persons):
                if not trustworthy[person]:
                    continue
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
            trustworthy.append(_trustworthy(row))
            out[index] = len(persons) - 1
    return out


def _trustworthy(row: dict[str, Any]) -> bool:
    """这一簇够不够「像一个人」：样本够多、而且簇内不是一盘散沙。

    没有 purity 字段的调用方（老数据/单测）按「不知道就信」处理；真实数据里
    speaker_centroids 一定会给。
    """
    purity = float(row.get("purity", 1.0))
    segments = int(row.get("seg_count", MIN_SEGMENTS))
    return purity >= MIN_PURITY and segments >= MIN_SEGMENTS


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


def mapping_of(rows: list[dict[str, Any]]) -> dict[str, str]:
    """设置键 `speaker.mapping` 的自动部分：只写**本集台词里有自报证据**的人。

    键带集号是必须的（集内标签跨集不可比）；没证据的行不写键——界面保持「角色A」，
    比硬塞一个「角色7」干净。名字本身要全剧够硬（strong_names），避免一句「我看看」
    就把人叫成「看看」。
    """
    strong = strong_names(rows)
    out: dict[str, str] = {}
    for row in rows:
        for name in self_names([str(text) for text in row.get("texts", ())]):
            if name in strong:
                out[f"{int(row['episode_number'])}|{row['label']}"] = name
                break
    return out


def self_names(texts: list[str]) -> list[str]:
    """这一批台词里「我自己说的名字」，按出现次数降序（确定性顺序）。"""
    hits: dict[str, int] = {}
    for text in texts:
        for pattern in _SELF_ID:
            for match in pattern.finditer(text):
                candidate = match.group(1)
                if candidate not in _NOT_NAMES:
                    hits[candidate] = hits.get(candidate, 0) + 1
    return [name for name, _count in sorted(hits.items(), key=lambda item: (-item[1], item[0]))]


def strong_names(rows: list[dict[str, Any]]) -> set[str]:
    """全剧「够硬」的名字。

    证据分三档：`我叫/我是 X` 算硬自报；`我X，` 这种 ASR 吃掉「是」的形态算软自报；
    `X：` 这种被叫算称呼。判定：硬自报 ≥2，或任一自报 ≥1 且被叫过，或被叫 ≥3。

    真机教训（2026-12-05）：软自报单用会出「全包了」「不是人」这种假名——「我全包了。」
    「我不是人。」都符合那条正则。所以软自报必须再有被叫作证，孤证不认。
    """
    strict: dict[str, int] = {}
    loose: dict[str, int] = {}
    called: dict[str, int] = {}
    for row in rows:
        for text in (str(item) for item in row.get("texts", ())):
            for index, pattern in enumerate(_SELF_ID):
                bucket = strict if index == 0 else loose
                for match in pattern.finditer(text):
                    candidate = match.group(1)
                    if candidate not in _NOT_NAMES:
                        bucket[candidate] = bucket.get(candidate, 0) + 1
            for match in _VOCATIVE.finditer(text):
                candidate = match.group(1)
                if candidate not in _NOT_NAMES:
                    called[candidate] = called.get(candidate, 0) + 1
    strong: set[str] = set()
    for candidate in set(strict) | set(loose) | set(called):
        hard = strict.get(candidate, 0)
        soft = loose.get(candidate, 0)
        shout = called.get(candidate, 0)
        if hard >= 2 or ((hard + soft) >= 1 and shout >= 1) or shout >= 3:
            strong.add(candidate)
    return strong


def _unit(vector: Any) -> np.ndarray:
    array = np.asarray(vector, dtype="float32").reshape(-1)
    norm = float(np.linalg.norm(array))
    return array / max(norm, 1e-8)
