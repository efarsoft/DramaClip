"""编排数据模型（plan_data 统一结构，docs/service/02 §3）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from dramaclip.infra.compute import ComputeReport

AudioRole = Literal["original", "narration", "ducked"]
RawSourceMode = Literal["auto", "cross", "single"]


class TimelineSegment(BaseModel):
    """时间轴段：源集 + 起止 + 音频角色 + 转场 + 字幕指令（W7）。"""

    episode_id: str
    start: float
    end: float
    audio: AudioRole = "original"
    transition: Literal["cut", "fade", "black", "flash"] = "cut"
    subtitle_text: str | None = None
    emotion_label: str | None = None
    # 金句大字/高光混剪的说话人标签（见 raw_variants）：只做画面提示，不改旁白链。
    speaker_label: str | None = None
    # 本段旁白对应的 NarrationText.id：编排时由模式写入（与槽位一一配对），
    # TTS 回填时刷新、回退原声时清空。编剧据此读画面区间、导出侧据此取音，
    # 两处都禁止再靠位置索引推断。
    narration_id: str | None = None
    # 跨集尾接（S5）：`end` 越过本集时长时，超出的那段画面来自下一集的 `tail_start`
    # 起（`tail_end` 为空＝取到 `end - 本集时长`）。一段仍是一段——旁白只有一条、
    # 音频不断开，渲染层把两个源文件的片段拼起来当这一段的画面。
    # 不拆两条段共享 narration_id：拆开会在拼缝处各挂一次淡入淡出，声音被切一刀。
    tail_episode_id: str | None = None
    tail_start: float = 0.0
    tail_end: float | None = None

    def tail_window(self, episode_duration: float) -> tuple[str, float, float] | None:
        """(尾集 id, 尾起, 尾止)：没配尾接或本集源足够长就返回 None。"""
        if not self.tail_episode_id or self.tail_episode_id == self.episode_id:
            return None
        if episode_duration <= 0 or self.end <= episode_duration + 0.02:
            return None
        tail_start = max(self.tail_start, 0.0)
        tail_end = self.end - episode_duration if self.tail_end is None else self.tail_end
        if tail_end - tail_start <= 0.02:
            return None
        return self.tail_episode_id, tail_start, tail_end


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
    # 强结构槽位的时长软参考（超短钩子/CTA、片头引子/CTA）：由编排器按可用画面
    # 生成，只进写稿提示的上下文，不写进用户可见的 brief（brief 是职责口径）。
    pace_note: str = ""
    # 槽位在全篇里的叙事角色（如「身份与目标」「交易」「悬念」）：与 brief 分开，
    # prompt 只加这一行角色，具体写法仍交给文案链自由决定。
    role: str = ""
    # 本槽必须承担的那一条故事事实（从 StorySpine 落到具体槽）：与全局脊柱分开，
    # 让「谁要什么、谁挡、交易、反转、悬念」各有归属，不再由模型自己挑。
    fact: str = ""
    # 语义情绪档（见 `engines/tts/emotion.py`）：空串=不干预，按引擎原样发声。
    # 两路来源（`emotion.for_item`：显式 `emo` 优先，其次 `role`/`brief` 兜底）：
    # ①整篇线写稿时编剧可选标的语气（拿不准就不写，写了野词会被解析层丢掉）；
    # ②编排器按结构位置写的 role/brief（强拍、收尾引导……）。
    # 硬约束只有一条：**情绪不许当硬要求写进台词**——那会给模型心理上限，它会删
    # 事实、拆句、写成电报体（2026-12-08 裁决，2026-12-09 收窄为「可选标注」）。
    emo: str = ""


# 解说段间呼吸（v0.2.6 W2 停顿协议）：收短目标统一扣 0.3s——解说段音频
# 天然短于窗尾一拍，段间不再零呼吸地赶人。小空隙（<1s）不扣：呼吸与内容抢
# 窗时优先保内容。消费点=pipeline 定向收短目标。
PAUSE_BREATH_S = 0.30
PAUSE_BREATH_MIN_GAP_S = 1.0


class RawClipOptions(BaseModel):
    """纯原片模式的取材偏好。

    时长是软目标而不是硬门禁：句界吸附、话语前因和问答完整性扩窗后可能略超，
    不能为了卡秒把一句完整台词剪断。``source_mode`` 只表达跨集/单集偏好，候选
    不足时编排器仍回退，避免用户选了策略却出不了片。
    """

    target_duration_s: int | None = None
    source_mode: RawSourceMode = "auto"
    avoid_history: bool = True
    # 出片模板卡带给纯原片剪辑的形态标记（见 raw_variants.flavor_of）。
    variant_flavor: str | None = None


class StrategySpec(BaseModel):
    """推广策略（原案第五章；W4 内置默认，平台预设 W7 接入）。

    解说模式不设成片时长上下限：产品裁决是「时长让位于质量」（2026-09-29 业主）。
    纯原片的目标秒数是用户显式传入的软取材预算，由 ``raw`` 单独承载。
    """

    platform: str = "douyin"
    raw: RawClipOptions = Field(default_factory=RawClipOptions)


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


class KeyDialogueWindow(BaseModel):
    """全片解说的关键台词窗：该槽场景最强 ASR 句的源片绝对区间。

    `bed_level` 据此把该段原声床抬到关键档（35–40%）；旧库行缺该字段 → 空表，
    全部按普通档（25–30%）走。由 `modes_w8.build_full` 用
    `strongest_span_of` 现成信号算出，不新增 LLM 标注。
    """

    slot_id: str
    episode_id: str
    start: float
    end: float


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


class StoryBeat(BaseModel):
    """故事线的一个拍点：哪一集的哪一句台词（选题期已对转写逐句接地）。"""

    episode: int
    quote: str


class StoryWindow(BaseModel):
    """剪辑期回填：拍点定位到的源片窗口（方案卡「线内取场」摘要用）。"""

    episode: int
    quote: str
    start: float
    end: float
    role: str = ""  # beat / climax / ending


class Storyline(BaseModel):
    """零文案（纯原片）的故事线：选题期定线（拍点/爆点/结尾），剪辑期按线选窗。

    旧库行 / 未跑选题的兜底线可能只有 beats 或整段缺省：字段全带默认，
    读旧 plan_data 不缺键报错。
    """

    beats: list[StoryBeat] = Field(default_factory=list)
    climax: StoryBeat | None = None
    ending: StoryBeat | None = None
    windows: list[StoryWindow] = Field(default_factory=list)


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
    # 零文案（纯原片）故事线：beats/climax/ending 由选题期定、grounded；
    # windows 是剪辑期按线选场后回填的源片窗口。旧库行缺键为 None。
    storyline: Storyline | None = None
    # 选题证据警告（evidence_mode=warn 时的未接地/不足句数说明）：随 plan_data 落库，
    # 方案卡显示「证据待核」。与 defects 分开：不触发文案重写、不阻断出片；
    # 问题引文已从 spine.evidence 移除，这里只留人工核对线索。旧库行缺键为空表。
    evidence_warnings: list[str] = Field(default_factory=list)
    # 一剧三版的叙事任务：pull_new/follow_next/retain；空串=旧库行/未指定。
    # 只锁任务/素材范围/结尾类型，不存目标秒数——长度由故事决定。
    promo_task: str = ""
    # 候选画面窗：超短钩子按分值序全局选景；cross/full 按 slot_id 绑定槽位，
    # TTS 实测后在同事实候选窗里选可行组合。旧库行缺该键 → 空表，布局走原兜底。
    scene_pool: list[SceneCandidate] = Field(default_factory=list)
    # 全片解说的关键台词窗：每槽场景最强 ASR span；原声床按它抬到关键档。
    # 旧库行缺该键 → 空表（全部走普通档）。
    key_dialogue_windows: list[KeyDialogueWindow] = Field(default_factory=list)
    # 本方案配音时真实推理的算力回执（按引擎去重）。全缓存命中的方案为空表：
    # 空 = 这次没真正跑过合成，不是「未知」。
    compute: list[ComputeReport] = Field(default_factory=list)
    # 每段最终合成实际使用的引擎/音色/来源审计（含缓存命中与收短重配）。
    # 只存音色 ID 或本地参考音文件名，不存 API Key、文案和音频路径。
    voice_audit: list[dict[str, Any]] = Field(default_factory=list)
    # 规则审查未通过项（A1）：生成链在进程内塞进来，plan_runner 落
    # narration_plans.defects_json。exclude=True——不重复存进 plan_data JSON，
    # 方案正文与缺陷快照各占各的列。
    defects: list[dict[str, Any]] = Field(default_factory=list, exclude=True)
    # 有效增量自检报告（生成链挂载，落 narration_plans.increment_json；exclude=True）
    increment: dict[str, Any] | None = Field(default=None, exclude=True)
    # 复述质检结论（生成链内部传递，供有效增量判官引用；不落 plan_data）
    retell_passed: bool | None = Field(default=None, exclude=True)
    # 模板身份与冻结快照：规划时写入；旧方案缺省按 mode/行内 narration_mode 回退解析
    template_id: str = ""
    template_version: int = 0
    template_policy: dict[str, Any] | None = None
