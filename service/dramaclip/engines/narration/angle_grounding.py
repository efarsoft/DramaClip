"""选题期两条「该不该判死」的判定：道具出处与展示字段长度。

两者原本都是硬抛：道具名逐字不在转写里就整条角度重掷、理由超过 60 字就整批作废。

代价与收益不成比例——人名编造观众立刻出戏，所以人名要严；道具名换个说法观众
几乎感知不到，「手机」被 ASR 写成「手里」并不意味着剧里没有手机，为它判死一整
条片是拿最贵的代价换最便宜的收益。长度更是纯风格问题（业主裁决：字数不是太
重要，语义和层次更重要），截断即可，不该拦。

所以这里按「漏放的代价」定价：道具给出处就放行、没出处只留痕；长度统一截断。
"""

from __future__ import annotations

import re

#: 通用实物词。ASR 常把同一件东西写成人称句（「他掏出手机」），逐字匹配会漏，
#: 但这些词本身就是拍得到的实物，不构成编造。
_COMMON_PROPS: frozenset[str] = frozenset({
    "手机", "电话", "钥匙", "照片", "相片", "合同", "欠条", "借条", "病历",
    "戒指", "项链", "存折", "银行卡", "现金", "房产证", "房本", "结婚证",
    "离婚协议", "遗嘱", "户口本", "身份证", "工资条", "转账记录", "聊天记录",
    "录音", "视频", "亲子鉴定", "鉴定报告", "诊断书", "账本", "红包", "礼物",
    "行李箱", "信封", "录音笔", "U盘", "笔记本",
})

#: 名称里的通用后缀：去掉后的核心词命中转写也算有出处（「亲子鉴定报告」→「鉴定」）。
_PROP_SUFFIXES = ("报告", "证明", "照片", "单子", "本子", "记录", "协议", "合同", "证书")

#: 「首次出现」里带集号＝这个场合可被定位，配合 owner 构成第四层归因。
_EPISODE_HINT = re.compile(r"第\s*[0-9一二三四五六七八九十百]+\s*集")


def truncate(text: str, limit: int) -> str:
    """超长截到最后一个完整句读，截不动才硬切；空串原样返回。

    截断是展示层的事，不该让整条角度陪葬——长度是最便宜的失败，也是最贵的地点。
    """
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ("。", "；", "，", "、", " "):
        index = cut.rfind(mark)
        if index >= max(4, limit // 2):
            return cut[:index].rstrip("。；，、 ")
    return cut


def prop_is_grounded(
    name_norm: str, *, owner_norm: str, first_seen: str, transcript_norm: str
) -> bool:
    """四层归因，命中一层就算有出处（``*_norm`` 由调用方按同一口径归一过）。

    1. 名字逐字在转写里；
    2. 去掉通用后缀的核心词在转写里（「亲子鉴定报告」→「鉴定」在）；
    3. 名字是通用实物词（拍得到的东西，ASR 措辞差异不算编造）；
    4. 主人在这部剧里出现过，且首次出现的场合能定位到某一集。
    """
    if name_norm == "":
        return False
    if name_norm in transcript_norm:
        return True
    for suffix in _PROP_SUFFIXES:
        if name_norm.endswith(suffix) and len(name_norm) > len(suffix):
            core = name_norm[: -len(suffix)]
            if core and core in transcript_norm:
                return True
    if name_norm in _COMMON_PROPS:
        return True
    return (
        owner_norm != ""
        and owner_norm in transcript_norm
        and bool(_EPISODE_HINT.search(first_seen))
    )


def prop_warning(name: str) -> str:
    """无出处时的留痕：句子必须说清「照出」与「可能拍不到」两件事，别让人以为被拦了。"""
    return (
        f"证据道具「{name}」在原片转写里找不到出处：这条角度照常出片，"
        "但结尾「亮出物证」的镜头可能拍不到这件东西，出片后请看一眼这一段"
    )
