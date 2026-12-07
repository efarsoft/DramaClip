"""编排数据模型（plan_data 统一结构，docs/service/02 §3）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from dramaclip.infra.compute import ComputeReport

AudioRole = Literal["original", "narration", "ducked"]


class TimelineSegment(BaseModel):
    """时间轴段：源集 + 起止 + 音频角色 + 转场 + 字幕指令（W7）。"""

    episode_id: str
    start: float
    end: float
    audio: AudioRole = "original"
    transition: Literal["cut", "fade", "black", "flash"] = "cut"
    subtitle_text: str | None = None
    emotion_label: str | None = None
    # 本段旁白对应的 NarrationText.id：编排时由模式写入（与槽位一一配对），
    # TTS 回填时刷新、回退原声时清空。编剧据此读画面区间、导出侧据此取音，
    # 两处都禁止再靠位置索引推断。
    narration_id: str | None = None


class NarrationText(BaseModel):
    """旁白槽位：编排器定"这段画面要说什么"，编剧填 `text`，配音回填音频与时长。
    """

    id: str
    text: str = ""
    voice: str | None = None
    audio_path: str | None = None
    duration: float | None = None
    # 槽位职责，进编剧 prompt：如「原声之间的串联：承接上一幕、留下一幕的悬念」
    brief: str = ""
    # 槽位在全篇里的叙事角色（如「身份与目标」「交易」「悬念」）：与 brief 分开，
    # prompt 只加这一行角色，具体写法仍交给文案链自由决定。
    role: str = ""
    # 本槽必须承担的那一条故事事实（从 StorySpine 落到具体槽）：与全局脊柱分开，
    # 让「谁要什么、谁挡、交易、反转、悬念」各有归属，不再由模型自己挑。
    fact: str = ""


# 解说段间呼吸（v0.2.6 W2 停顿协议）：收短目标统一扣 0.3s——解说段音频
# 天然短于窗尾一拍，段间不再零呼吸地赶人。小空隙（<1s）不扣：呼吸与内容抢
# 窗时优先保内容。消费点=pipeline 定向收短目标。
PAUSE_BREATH_S = 0.30
PAUSE_BREATH_MIN_GAP_S = 1.0


class StrategySpec(BaseModel):
    """推广策略（原案第五章；W4 内置默认，平台预设 W7 接入）。

    不设成片时长上下限：产品的裁决是「时长让位于质量」（2026-09-29 业主）——
    段长=实测音频时长（时长服从故事），掐着秒数做片只会牺牲叙事完整度。
    """

    platform: str = "douyin"


class SceneCandidate(BaseModel):
    """候选画面窗，供 TTS 实测时长到手后二次选景。

    ``slot_id`` 为空时保留超短钩子的全局候选池语义；非空时表示该窗只服务
    指定槽位，窗内必须保留该槽位已经绑定的剧情事实。``order`` 是叙事顺序，
    ``priority`` 是同一槽位内的优选顺序，``align`` 决定旁白在窗内的落位方式。
    """

    episode_id: str
    start: float
    end: float
    slot_id: str | None = None
    order: int = 0
    priority: int = 0
    align: Literal["right", "left"] = "right"


class RelationshipEdge(BaseModel):
    """人物关系边：谁和谁、什么关系、谁欠谁。

    关系不是装饰：同一句台词，放在「夫妻」和「上下级」里含义完全不同。选题期
    先把关系账定下来，文案层才能把「谁怕谁、谁欠谁、谁有资格说这句话」讲对，
    而不是每段重新猜人物立场。``source``/``target`` 必须落在 ``StorySpine.cast``。
    """

    source: str
    target: str
    relation: str
    # 这段关系里未结的债/把柄/承诺：推动下一步的压力来源；没有就留空。
    debt: str = ""
    # 关系此刻的状态（如「表面和睦/已经破裂/当众翻脸」），供文案判断语气。
    status: str = ""


class EvidenceProp(BaseModel):
    """可拍出来的证据道具：物证/文件/金额/信物，不是抽象情绪。

    观众记住一条片，往往不是因为剧情梗概，而是因为一件能被镜头指认的东西。
    选题期把它定成资产：谁持有、指向谁、第一次在哪出现、最后在哪兑现。
    ``name`` 必须能在转写原文里找到，防止模型编一件剧里没有的物证。
    """

    prop_id: str
    name: str
    owner: str = ""
    # 这件道具指向/压住的人：证据的价值在于「能证明谁」。
    target: str = ""
    # 第一次出现的位置（集号/时间/事件），如「第 3 集分家宴」。
    first_seen: str = ""
    # 最后一次兑现的位置，如「第 10 集公堂对质」；未兑现留空。
    payoff: str = ""
    # 此刻的状态：埋下/被抢/亮出/被调包/已兑现。
    status: str = ""


class StorySpine(BaseModel):
    """一条片的叙事脊柱：选题期定型，全篇文案共用同一份事实。

    不是句子模板：只规定「谁、要什么、谁挡、交易、反转、悬念」这些事实，
    每个槽位怎么措辞仍由文案链自由决定。``evidence`` 是从原转写摘的支撑句，
    选题验收时逐句核对，防止把不存在的目标或金额讲成事实。
    """

    protagonist: str
    goal: str
    counterpart: str
    transaction: str = "没有"
    turn: str = "没有"
    cliffhanger: str
    # 人物表： canonical names/aliases that appear in the transcript. 文案层据此
    # 统一称呼，避免同一人一会儿「白纱女人」一会儿「洛依」；不是角色小传。
    cast: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    # 关系账与证据道具：旧库行没有这两个键时为空表，文案层优雅跳过。
    relationships: list[RelationshipEdge] = Field(default_factory=list)
    evidence_props: list[EvidenceProp] = Field(default_factory=list)


class PlanData(BaseModel):
    """narration_plans.plan_data 的结构化定义。"""

    mode: str
    timeline: list[TimelineSegment] = Field(default_factory=list)
    narration_texts: list[NarrationText] = Field(default_factory=list)
    strategy: StrategySpec = Field(default_factory=StrategySpec)
    # 编排来源：rule=规则预算（默认）；llm_script=LLM 剧本驱动
    planner: str = "rule"
    # 剧本清洗层丢掉的段数（未知集号/越界/重叠/空文案）：仅 llm_script 链会写，
    # 其余模式恒为 0。方案卡据此显示「剧本丢弃 N 段」，把悄悄变短讲成明账。
    dropped_segments: int = 0
    # 叙事母题（story_arc 卡之一）：选题时定、随方案落库，方案卡据此显示母题徽标。
    # 空串 = 旧库行 / 桩环境（角度没带母题），卡面跳过即可。
    arc: str = ""
    # 声口种子中文名（风格种子批）：随方案落库，方案卡据此显示声口徽标——
    # 「同剧两次生成结果不一样」从此可解释。空串 = 旧库行 / 种子关，卡面跳过。
    style_seed: str = ""
    # 选题期定型的叙事脊柱（StorySpine）：文案层只读、不重写；旧库行/零文案模式为空。
    spine: StorySpine | None = None
    # 一剧三版的叙事任务：pull_new/follow_next/retain；空串=旧库行/未指定。
    # 只锁任务/素材范围/结尾类型，不存目标秒数——长度由故事决定。
    promo_task: str = ""
    # 候选画面窗：超短钩子按分值序全局选景；cross/full 按 slot_id 绑定槽位，
    # TTS 实测后在同事实候选窗里选可行组合。旧库行缺该键 → 空表，布局走原兜底。
    scene_pool: list[SceneCandidate] = Field(default_factory=list)
    # 本方案配音时真实推理的算力回执（按引擎去重）。全缓存命中的方案为空表：
    # 空 = 这次没真正跑过合成，不是「未知」。
    compute: list[ComputeReport] = Field(default_factory=list)
    # 规则审查未通过项（A1）：生成链在进程内塞进来，plan_runner 落
    # narration_plans.defects_json。exclude=True——不重复存进 plan_data JSON，
    # 方案正文与缺陷快照各占各的列。
    defects: list[dict[str, Any]] = Field(default_factory=list, exclude=True)
