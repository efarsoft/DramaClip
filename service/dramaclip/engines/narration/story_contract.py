"""叙事合同：把「角色功能」和「本槽事实」从各模式里抽出来统一绑定。

分层写作的骨架不是更多句子规则，而是每一拍都明确：
- 它在全篇里干什么（role）；
- 它必须承担哪一条已核实的事实（fact）。

`StorySpine` 是选题期定下的全局合同；这里负责把它拆到具体槽位，并给没有显式
角色的模式补上功能位。模式只决定「怎么排」，不再各自维护一套角色文案。
"""

from __future__ import annotations

from dramaclip.engines.narration.models import NarrationText, PlanData, StorySpine

#: 收尾槽的唯一一份契约（九模式共用）。**别再往各模式里抄一遍**——
#: 这句话原来在四处各写一份（交叉解说、超短悬念、双人对谈、片头解说），改一处忘
#: 三处，于是抽检包里同时存在「两句制」和「一句 15 字」，模型拿到哪份就按哪份写，
#: CTA 不成句 44/50 就是这么来的。模式之间只在「第一句干什么」上有差异，那点差异
#: 用参数传，不许各自复制整段。
_CREVICE_DEFAULT = (
    "扣住本幕反转的具体动作或撕开的新缺口，带一个锚点词（金额/物件/称呼，"
    "摘自原片台词，禁止编造情节），不剧透最大反转"
)
#: 收尾第二句（导看动作）的措辞：全系统只有这一份。
#: 2026-12-08 业主裁决：CTA 非必须——多数片子靠剧情、故事性与吸引力让人自己点，
#: 收尾停在悬念最高点就成立，不要求补一句导看口播。
CTA_SENTENCE = (
    "导看动作可选：不写导看也行，停在悬念上就是完整收尾；要写就单独成句、"
    "十二字以内（如「点击左下角看全集」），不与上半句连读"
)


def closing_brief(crevice: str = _CREVICE_DEFAULT, *, ban: str = "禁止关注/点赞/收藏") -> str:
    """收尾槽 brief：一到两句、各成一句、导看动作可选。

    `crevice` 只换第一句写什么（交叉解说扣反转、超短悬念撕新缺口、对谈下定论、
    片头留缺口），`ban` 只换禁语的措辞。**结构本身（句号断开、不连成长句）不可被
    模式覆盖**——那是审查器判收尾成句的尺子；但「必须有第二句导看」不再是硬要求。
    """
    return (
        "收尾写一到两句、各成一句、中间用句号断开（不许连成一个长句）："
        f"第一句{crevice}；"
        f"{CTA_SENTENCE}；{ban}"
    )


#: 默认形态（全片解说、剧情解说、内心独白、长剧情共用这一条）。
CLOSING_BRIEF = closing_brief()

# 槽位角色按叙事顺序排：开篇定人定目标，中段分摊压力/交易/反转/后果，收尾留悬念。
ROLE_BRIEFS: dict[str, str] = {
    "身份与目标": "先说清谁是主角、他要什么、谁在挡他；不解释设定，不铺氛围",
    "压力": "写对手这步新增的压力：他做了什么、把主角逼到什么处境；只讲这一步，不回头补前史",
    "交易": (
        "写清钱/物/证据/人情从谁手里到谁手里、换来了什么；脊柱没写交易，"
        "就写谁夺走了什么、代价落在谁身上"
    ),
    "反转": "写清谁的身份/立场/筹码翻了，翻之前观众以为是什么；不要把反转只丢成一句结果",
    "后果": "写这一步之后谁失去什么、谁付出代价；落到具体物件/金额/关系，不写空泛评价",
    "推进": "只补前面还没讲透的那一环（身份、交易或代价），禁止复述已讲信息",
    "悬念": "写此刻还悬着什么、观众下一段最想知道什么；不提前揭答案",
    # 收尾两句制：文案只此一份，见上方 CLOSING_BRIEF（原来在四个模式里各写一份）。
    "收尾引导": CLOSING_BRIEF,
    "开场钩子": "第一句必须是冲突/反差本体；不复述梗概，不铺氛围",
}

# 中段槽位的角色序列：槽少时保留「压力→后果→悬念」的因果骨架，不把悬念挤掉。
MIDDLE_ROLES: dict[int, tuple[str, ...]] = {
    1: ("悬念",),
    2: ("压力", "悬念"),
    3: ("压力", "后果", "悬念"),
    4: ("压力", "反转", "后果", "悬念"),
    5: ("压力", "交易", "反转", "后果", "悬念"),
    6: ("压力", "交易", "反转", "后果", "推进", "悬念"),
}

# 两槽模式不是「身份→收尾」：钩子段本身就是开场，末槽才是 CTA。
_TWO_SLOT_ROLES = {
    "intro_narration": ("开场钩子", "收尾引导"),
    "ultra_short_hook": ("开场钩子", "收尾引导"),
}

_FACT_FIELDS: dict[str, tuple[str, ...]] = {
    "身份与目标": ("protagonist", "goal"),
    "压力": ("counterpart",),
    "交易": ("transaction",),
    "反转": ("turn",),
    "悬念": ("cliffhanger",),
}


def roles_for(mode: str, count: int) -> list[str]:
    """按模式与槽位数给功能位；两槽钩子模式不硬套全片骨架。"""
    if count <= 0:
        return []
    special = _TWO_SLOT_ROLES.get(mode)
    if special and count == 2:
        return list(special)
    if count == 1:
        return ["收尾引导"]
    if count == 2:
        return ["身份与目标", "收尾引导"]
    middle = MIDDLE_ROLES[min(count - 2, max(MIDDLE_ROLES))]
    roles = ["身份与目标", *middle, "收尾引导"]
    while len(roles) < count:
        roles.insert(-1, "推进")
    return roles[:count]


def _fact_for(role: str, spine: StorySpine | None) -> str:
    if spine is None:
        return ""
    fields = _FACT_FIELDS.get(role)
    if not fields:
        return ""
    parts = []
    for field in fields:
        value = str(getattr(spine, field) or "").strip()
        if value and value != "没有":
            parts.append(value)
    if role == "身份与目标" and len(parts) == 2:
        return f"主角：{parts[0]}；他要：{parts[1]}"
    if role == "压力":
        return f"挡他的人：{parts[0]}" if parts else ""
    labels = {"交易": "交易", "反转": "反转", "悬念": "悬念"}
    return f"{labels[role]}：{parts[0]}" if parts else ""


def bind_contract(plan: PlanData, spine: StorySpine | None = None) -> PlanData:
    """把角色与事实绑定到每个槽；已有角色保留，空角色按模式补位。

    这是编排层的唯一入口：模式负责画面和时间轴，这里负责叙事合同。重复调用
    幂等，不会覆盖脚本驱动已经写好的 role/fact。``spine`` 省略时用方案自带
    的脊柱，避免调用方忘了传、事实整段空掉。
    """
    spine = spine or plan.spine
    texts = plan.narration_texts
    if not texts:
        return plan.model_copy(update={"spine": spine})
    roles = roles_for(plan.mode, len(texts))
    bound: list[NarrationText] = []
    for index, text in enumerate(texts):
        role = text.role or roles[min(index, len(roles) - 1)]
        fact = text.fact or _fact_for(role, spine)
        bound.append(text.model_copy(update={"role": role, "fact": fact}))
    return plan.model_copy(update={"narration_texts": bound, "spine": spine})


def asset_block(spine: StorySpine | None) -> str:
    """关系账与证据道具的统一渲染：选题 prompt 与逐槽文案 prompt 共用一份。

    两块都只渲染有内容的项：旧库方案没有新字段时不出现空标题、不占 prompt。
    关系行写「谁→谁：关系；欠什么；此刻状态」，道具行写「名（id）：在谁手里，
    指向谁，首次出现/兑现/状态」——文案层据此定立场、找结尾落点。
    """
    if spine is None:
        return ""
    sections: list[str] = []
    if spine.relationships:
        lines = [
            f"- {edge.source}→{edge.target}：{edge.relation}"
            + (f"；欠着：{edge.debt}" if edge.debt.strip() else "")
            + (f"；此刻：{edge.status}" if edge.status.strip() else "")
            for edge in spine.relationships
        ]
        sections.append("关系账（写台词前先按这张表定立场）：\n" + "\n".join(lines))
    if spine.evidence_props:
        lines = [
            f"- {prop.name}（{prop.prop_id}）：在{prop.owner or '未提供'}手里，"
            f"指向{prop.target or '无'}；首次出现：{prop.first_seen or '未提供'}；"
            f"兑现：{prop.payoff or '未兑现'}；状态：{prop.status or '未提供'}"
            for prop in spine.evidence_props
        ]
        sections.append("证据道具（结尾必须落在这件东西上）：\n" + "\n".join(lines))
    return "\n" + "\n".join(sections) if sections else ""
