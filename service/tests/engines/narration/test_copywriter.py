"""narration.copywriter：槽位 → LLM → 文案。降级禁止，故所有失败路径都必须是异常。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import casting, copywriter
from dramaclip.engines.narration.models import (
    EvidenceProp,
    RelationshipEdge,
    StorySpine,
    StrategySpec,
)
from dramaclip.engines.narration.modes_w8 import build_full
from dramaclip.engines.narration.story_contract import bind_contract
from dramaclip.engines.semantic.llm_client import (
    LlmResponseFormatError,
    LlmUnavailable,
)
from dramaclip.engines.semantic.models import ConflictScore
from tests.llm_stub import patch_client_for

_SETTINGS = {
    "llm.base_url": "http://llm.test/v1",
    "llm.api_key": "sk-test",
    "llm.model": "test-model",
    "_project_name": "透视眼",
    "_genre": "复仇虐渣",
    "_style_directives": "强节奏，多用短句砸爽点",
}

# Task 4 传的是 pipeline 的模式标签表；这里用一个真标签，不传空串糊过去
_MODE_LABEL = "全片解说"

_SCENES = [
    ConflictScore(scene_index=i, start=i * 12.0, end=i * 12.0 + 10.0, score=s)
    for i, s in enumerate([60, 85, 45, 90])
]

_SEGMENTS = [
    AsrSegment(start=i * 12.0 + 1, end=i * 12.0 + 5, text=f"第 {i} 幕的原话")
    for i in range(4)
]

# 单集夹具：一张只有一集的取材原料表。跨集的用例在下面自己搭两集。
_MATERIAL: casting.MaterialByEpisode = {
    "ep1": casting.EpisodeMaterial(number=1, asr=_SEGMENTS)
}


class FakeLlm:
    """按队列应答 chat_json，记录每次 system/user 供断言。"""

    calls: list[str] = []
    systems: list[str] = []
    queue: list[Any] = []

    def __init__(self, _config: Any, timeout_s: float = 60.0) -> None:
        self.timeout_s = timeout_s

    def chat_json(self, system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        FakeLlm.calls.append(user)
        FakeLlm.systems.append(system)
        item = FakeLlm.queue.pop(0) if len(FakeLlm.queue) > 1 else FakeLlm.queue[0]
        if isinstance(item, Exception):
            raise item
        return item


def _plan():
    return build_full(casting.stamp([(1, "ep1", _SCENES)]), StrategySpec())


def _lines() -> dict[str, Any]:
    return {
        "lines": [
            {"id": f"full-{i + 1}", "text": text}
            for i, text in enumerate(
                [
                    "他背着玄铁锅下了山",
                    "赵狂当众羞辱陆家",
                    "比武台上剑指咽喉",
                    "锅一脱修为当场解封",
                ]
            )
        ]
    }


@pytest.fixture()
def llm(monkeypatch: pytest.MonkeyPatch) -> Any:
    FakeLlm.calls = []
    FakeLlm.systems = []
    FakeLlm.queue = []
    patch_client_for(monkeypatch, copywriter, FakeLlm)
    monkeypatch.setattr(copywriter, "_COPY_RETRY_BACKOFF_S", (0.0, 0.0))
    return FakeLlm


def test_fills_every_slot_and_flips_planner(llm: Any) -> None:
    llm.queue = [_lines()]
    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert plan.planner == "llm_script"
    assert [t.text for t in plan.narration_texts] == [
        "他背着玄铁锅下了山",
        "赵狂当众羞辱陆家",
        "比武台上剑指咽喉",
        "锅一脱修为当场解封",
    ]


def test_closing_length_feedback_retries_once(llm: Any) -> None:
    long_lines = _lines()
    long_lines["lines"][-1]["text"] = (
        "他站在雨里看着远处的灯光，一句话也说不出来，心里却清楚这件事远远没有结束，"
        "那些被压住的真相早晚会重新回到所有人面前。"
    )
    short_lines = _lines()
    llm.queue = [long_lines, short_lines]

    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )

    assert len(llm.calls) == 2
    assert "收尾句过长" in llm.calls[1]
    assert plan.narration_texts[-1].text == short_lines["lines"][-1]["text"]
    assert all(
        defect.get("rule_id") != "COPY_SENTENCE_LENGTH"
        for defect in plan.defects
    )


def test_prompt_carries_slot_brief_and_local_transcript(llm: Any) -> None:
    """台词必须按槽位各自的画面区间分发——只在 prompt 里"出现过"等于没验。"""
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    prompt = llm.calls[0]
    assert "透视眼" in prompt and "复仇虐渣" in prompt
    assert "强节奏" in prompt, "口味层指令未注入"
    assert "模式：全片解说" in prompt, "模式标签未进 prompt"
    block = prompt.split("[full-2]")[1].split("[full-3]")[0]
    assert "要做的事：" in block and "角色：压力" in block, "槽位角色与职责须随本槽进 prompt"
    assert "画面区间：12.0-22.0s" in block, "区间必须取自配对画面段"
    assert "第 1 幕的原话" in block, "台词必须落在自己区间的槽位下"
    assert "第 0 幕的原话" not in block and "第 2 幕的原话" not in block, "槽位之间不许串台词"


def test_prompt_carries_per_episode_cast_terms(llm: Any) -> None:
    """本集「剧里怎么喊人」必须进填词 prompt：模型手里没有合法称呼，只能自己编。"""
    tagged = [
        AsrSegment(start=i * 12.0 + 1, end=i * 12.0 + 5, text=f"第 {i} 幕的原话", speaker="角色A")
        for i in range(4)
    ]
    material: casting.MaterialByEpisode = {
        "ep1": casting.EpisodeMaterial(
            number=1, asr=tagged, cast=("大哥", "老板", "石头")
        )
    }
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), material, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    prompt = llm.calls[0]
    assert "剧里怎么喊人" in prompt
    assert "第1集：大哥、老板、石头" in prompt
    assert "不是「谁是谁」" in prompt, "只给词不给归属，别让模型以为这是对应表"
    assert "[角色X] 是声纹标签" in prompt


def test_cast_block_is_silent_when_no_terms(llm: Any) -> None:
    """没有称呼证据就不占 prompt：空表不写标题，不诱导模型自己造名字。"""
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert "剧里怎么喊人" not in llm.calls[0]


def test_partial_rewrite_asks_only_for_target_slots() -> None:
    """局部重写的输出契约只含目标槽：别再让模型回全稿，白烧 completion。"""
    system, _user = copywriter.build_copy_request(
        _plan(),
        _MATERIAL,
        _SETTINGS,
        mode_label=_MODE_LABEL,
        angle_block="",
        target_ids={"full-2"},
    )
    assert "只写下面标记「重写本槽」的槽位" in system
    assert "一个不少、一个不多" in system
    assert "为每个槽位各写一条解说文案" not in system


def test_prompt_has_no_character_cap(llm: Any) -> None:
    """篇幅由内容决定：提示词明确不设字数上限，不再用行帽逼模型删事实。"""
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert "不设字数上限" in llm.systems[0]
    assert "每条不超过" not in llm.systems[0]


def test_long_copy_is_accepted_without_retry(llm: Any) -> None:
    """长文案不再触发填词期重试：是否放得下交给 TTS 实测时长与布局重排。"""
    lines = _lines()
    lines["lines"][0]["text"] = "字" * 200
    lines["lines"][-1]["text"] = "锅一脱修为当场解封，点击左下角看全集。"
    llm.queue = [lines]
    filled = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert filled.narration_texts[0].text == "字" * 200
    assert len(llm.calls) == 1, "字数不该触发重问"


def test_prompt_carries_the_story_spine(llm: Any) -> None:
    """选题期定型的六项事实只进一次 prompt，槽位角色另起一行——不加生成侧句式规则。"""
    spine = StorySpine(
        protagonist="沈修远",
        goal="夺回父亲留下的药方",
        counterpart="族长扣着药方逼他断亲",
        transaction="族长用一百两银子换他退出族谱",
        turn="药方早被换成假的",
        cliffhanger="真药方在谁手里",
        cast=["沈修远", "族长"],
        relationships=[
            RelationshipEdge(
                source="沈修远",
                target="族长",
                relation="被逐出族谱的亲子与掌族权的族长",
                debt="族长扣着药方逼他断亲",
                status="已经当众翻脸",
            )
        ],
        evidence_props=[
            EvidenceProp(
                prop_id="medicine-recipe",
                name="药方",
                owner="族长",
                target="沈修远",
                first_seen="第 3 集断亲宴",
                payoff="第 10 集公堂对质",
                status="被调包",
            )
        ],
    )
    plan = bind_contract(_plan(), spine)
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        plan, _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    prompt = llm.calls[0]
    assert "【故事事实" in prompt
    assert "他要什么：夺回父亲留下的药方" in prompt
    assert "交易：族长用一百两银子换他退出族谱" in prompt
    assert "结尾悬念：真药方在谁手里" in prompt
    assert "沈修远、族长" in prompt
    assert "稳定代称" in prompt and "一一对应" in prompt
    assert "关系账" in prompt and "沈修远→族长：被逐出族谱的亲子与掌族权的族长" in prompt
    assert "证据道具" in prompt and "药方（medicine-recipe）" in prompt
    assert "状态：被调包" in prompt
    assert "本槽事实：主角：沈修远；他要：夺回父亲留下的药方" in prompt


def test_local_rewrite_only_updates_target_slots(llm: Any) -> None:
    """局部重写：只输出目标槽，其余槽给旧文案当上下文，落库时逐字不动。"""
    plan = _plan()
    for text in plan.narration_texts:
        text.text = f"{text.id} 旧稿"
    target = plan.narration_texts[1].id
    llm.queue = [{"lines": [{"id": target, "text": "只改这一句"}]}]
    out = copywriter.write_plan_copy(
        plan,
        _MATERIAL,
        _SETTINGS,
        mode_label=_MODE_LABEL,
        angle_block="",
        rewrite_notes="局部重写：只改这一句",
        target_ids=[target],
    )
    prompt = llm.calls[0]
    assert "重写本槽" in prompt and "上下文，不要重写" in prompt
    context_id = plan.narration_texts[0].id
    assert f"{context_id} 旧稿" in prompt, "非目标槽的旧文案要作为上下文出现"
    assert next(t for t in out.narration_texts if t.id == target).text == "只改这一句"
    assert next(t for t in out.narration_texts if t.id != target).text.endswith("旧稿")


def test_local_rewrite_rejects_an_unknown_slot(llm: Any) -> None:
    """点错槽位必须响亮失败：静默忽略会让整次重写变成空操作。"""
    plan = _plan()
    with pytest.raises(ValueError, match="不存在的槽位：nope"):
        copywriter.write_plan_copy(
            plan,
            _MATERIAL,
            _SETTINGS,
            mode_label=_MODE_LABEL,
            angle_block="",
            target_ids=["nope"],
        )


def test_slot_without_transcript_forbids_invention(llm: Any) -> None:
    """无转写可依据时（该区间一句台词没有）必须明写"不得编造"：每个槽位都得看到这句。"""
    llm.queue = [_lines()]
    silent = {"ep1": casting.EpisodeMaterial(number=1, asr=[])}
    copywriter.write_plan_copy(_plan(), silent, _SETTINGS, mode_label=_MODE_LABEL, angle_block="")
    prompt = llm.calls[0]
    assert prompt.count("（该区间无台词转写") == len(_SCENES), "每个空区间槽位都要有禁止编造的提示"


def test_slot_block_carries_in_window_visual_frames(llm: Any) -> None:
    """语义层声画对位：取材区间内的画面轨帧逐条进该槽位块；区间外的不许串槽。"""
    framed = {
        "ep1": casting.EpisodeMaterial(
            number=1,
            asr=_SEGMENTS,
            frames=(
                {"t": "5.0", "shot": "中景", "scene": "破庙", "people": "主角",
                 "action": "擦锅", "mood": "隐忍"},
                {"t": "15.0", "shot": "特写", "scene": "桌案", "people": "反派",
                 "action": "摔杯", "mood": "暴怒"},
                {"t": "40.0", "shot": "远景", "scene": "山门", "action": "下雪"},
            ),
        )
    }
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), framed, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    prompt = llm.calls[0]
    block = prompt.split("[full-2]")[1].split("[full-3]")[0]
    assert "区间内画面轨" in block and "15.0s 特写" in block, "区间内帧必须进本槽位块"
    assert "40.0s 远景" not in block and "5.0s 中景" not in block, "区间外帧不许串槽位"


def test_missing_slot_raises(llm: Any) -> None:
    llm.queue = [{"lines": [{"id": "full-1", "text": "只写了一条"}]}]
    with pytest.raises(ValueError, match="漏了 3 个槽位"):
        copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )


def test_retries_once_then_raises(llm: Any) -> None:
    llm.queue = [LlmUnavailable("网关 502"), {"lines": []}]
    with pytest.raises(ValueError, match="网关 502") as excinfo:
        copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert len(llm.calls) == 2, "应重试一次"
    # 槽位 id 只出现在漏答详情里一次：包装语再列一遍等于给队列页刷屏
    assert str(excinfo.value) == (
        "编剧未产出合格文案：LlmUnavailable: 网关 502；"
        "ValueError: 编剧漏了 4 个槽位：full-1, full-2, full-3, full-4"
    )


def test_unconfigured_llm_raises_before_prompt(llm: Any) -> None:
    settings = dict(_SETTINGS)
    settings["llm.model"] = ""
    with pytest.raises(LlmUnavailable, match="解说文案由模型产出"):
        copywriter.write_plan_copy(
            _plan(), _MATERIAL, settings, mode_label=_MODE_LABEL, angle_block=""
        )
    assert llm.calls == []


def test_unknown_ids_never_count_as_answers(llm: Any) -> None:
    """模型自己造 id 等于一条没答：不按位置凑数，也不让野生日 id 拿到校验资格。

    四条 id 全不在 plan 里，其中一条还很长——若未知 id 没被 `key not in wanted`
    的丢弃分支处理，报错会被那条不存在的槽位劫持，
    而真正该说的是「我们问的 4 个槽位一个都没回」。
    """
    llm.queue = [{"lines": [
        {"id": "full-9", "text": "模型自造的槽位" + "长" * 80},
        {"id": "full-0", "text": "还是自造的"},
        {"id": "intro-2", "text": "这轮回的压根不是 full_narration 的 id"},
        {"id": "dual-1", "text": "第四条也是"},
    ]}]
    with pytest.raises(ValueError, match="漏了 4 个槽位") as excinfo:
        copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    message = str(excinfo.value)
    assert "full-1, full-2, full-3, full-4" in message, "报错须点名我们要的槽位"
    assert "full-9" not in message, "未知 id 应被静默丢弃，不该出现在报错里"
    assert len(llm.calls) == 2, "答非所问同样要重问一次"


def test_empty_answer_counts_as_no_answer(llm: Any) -> None:
    """某槽位交白卷就是没交：漏答报错必须点名它，绝不能把空串当解说填进成片。"""
    blanked = _lines()
    blanked["lines"][1]["text"] = ""
    llm.queue = [blanked]
    with pytest.raises(ValueError, match="漏了 1 个槽位") as excinfo:
        copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert "full-2" in str(excinfo.value)
    assert len(llm.calls) == 2, "空答同样要重问一次"


def test_trace_lands_on_the_raise_path(llm: Any, tmp_path: Path) -> None:
    """抛异常也必须留痕：那个文件是唯一能事后审计「模型到底被问了什么」的证据。"""
    llm.queue = [{"lines": [{"id": "full-1", "text": "只回了一条"}]}]
    with pytest.raises(ValueError, match="漏了 3 个槽位"):
        copywriter.write_plan_copy(
            _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block="",
            trace_dir=tmp_path
        )
    traces = list(tmp_path.glob("llm_copy_full_narration_*.json"))
    assert len(traces) == 1, f"失败路径同样要落盘，实得 {traces}"
    payload = json.loads(traces[0].read_text(encoding="utf-8"))
    assert "full-2" in payload["attempts"][0]["error"], "留痕要点名漏答的槽位"
    assert "画面区间" in payload["user"], "留痕要能还原模型实际看到的区间"


def test_slot_without_paired_segment_raises(llm: Any) -> None:
    """槽位没有配对画面段＝编排器漏写 narration_id：抛，绝不退化成"没有区间的槽位"瞎写。"""
    stripped = _plan()
    plan = stripped.model_copy(update={
        "timeline": [
            segment.model_copy(update={"narration_id": None}) for segment in stripped.timeline
        ]
    })
    llm.queue = [_lines()]  # 就算真去问网关，答案也是齐的：红线只能来自"压根不该问"
    with pytest.raises(ValueError, match="full-1 没有配对画面段"):
        copywriter.write_plan_copy(
            plan, _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
        )
    assert llm.calls == [], "prompt 都拼不出来，不该浪费一次网关调用"


_ANGLE_BLOCK = (
    "\n本条片的取材角度：复仇线"
    "\n这条角度为什么成立：第 3 集反杀最狠"
    "\n开场钩子首句（第一个槽位据此下笔，可改写措辞但不得换卖点）：他跪着进了门"
)


def test_angle_block_reaches_the_prompt(llm: Any) -> None:
    """角度是 K 条方案唯一的差异化来源：它没进 prompt，K 条就只是同一部片切 K 次。"""
    llm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label="全片解说", angle_block=_ANGLE_BLOCK
    )
    prompt = llm.calls[0]
    assert "复仇线" in prompt, "角度名未进 prompt"
    assert "第 3 集反杀最狠" in prompt, "选题理由未进 prompt"
    assert "他跪着进了门" in prompt, "钩子首句未进 prompt"


def test_angle_block_is_not_written_into_the_copy(llm: Any) -> None:
    """角度块是给模型的指令，不是文案：落库的 text 必须仍是模型答的那句。"""
    llm.queue = [_lines()]
    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label="全片解说", angle_block=_ANGLE_BLOCK
    )
    assert all("复仇线" not in text.text for text in plan.narration_texts)
    assert all("他跪着进了门" not in text.text for text in plan.narration_texts)


def _two_episode_plan() -> tuple[Any, casting.MaterialByEpisode]:
    """跨集夹具：两个槽位压在**同样的 12.0-22.0s**，只是分属两集。

    秒轴刻意重合，因为活库实测十集的场景起点全部从 `0.0` 开始——集与集的集内相对秒
    互相覆盖是常态而不是边角情况。摊平一张 ASR 表按秒过滤的实现，在这里会把两集的
    对白都塞进每一个槽位。
    """
    scenes = casting.stamp(
        [
            (1, "ep1", [ConflictScore(scene_index=0, start=12.0, end=22.0, score=90)]),
            (2, "ep2", [ConflictScore(scene_index=0, start=12.0, end=22.0, score=88)]),
        ]
    )
    plan = build_full(scenes, StrategySpec())
    material: casting.MaterialByEpisode = {
        "ep1": casting.EpisodeMaterial(
            number=1, asr=[AsrSegment(start=13.0, end=16.0, text="第一集的原话")]
        ),
        "ep2": casting.EpisodeMaterial(
            number=2, asr=[AsrSegment(start=13.0, end=16.0, text="第二集的原话")]
        ),
    }
    return plan, material


def test_a_slot_is_grounded_in_its_own_episodes_dialogue(llm: Any) -> None:
    """跨集时间轴上，槽位只能读**它那一集**的台词（规格 §1 跨集的前置条件）。

    这是本轮最关键的一条用例：错的取材不会报错、不会降级，成片看着完全正常，
    而解说讲的是另一集的事。system prompt 明写「情节、细节、称谓只能来自给定台词」，
    所以模型会老老实实照着**喂错的那份台词**写——缺陷在喂料侧，不在模型侧。

    前两个断言钉的是**夹具前提**：两集的秒轴必须重合，否则摊平实现也能碰巧答对，
    这条用例就变成一条永远绿、什么也没守着的断言（B6 同一类）。
    """
    plan, material = _two_episode_plan()
    assert [seg.episode_id for seg in plan.timeline] == ["ep1", "ep2"], "夹具前提塌了"
    assert [(seg.start, seg.end) for seg in plan.timeline] == [(12.0, 22.0)] * 2, (
        "夹具前提塌了：两集的秒轴必须重合，否则摊平实现也能碰巧答对"
    )
    llm.queue = [
        {
            "lines": [
                {"id": text.id, "text": f"{text.id} 的解说"}
                for text in plan.narration_texts
            ]
        }
    ]
    copywriter.write_plan_copy(
        plan, material, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    prompt = FakeLlm.calls[0]
    head, _, tail = prompt.partition("[full-2]")
    assert "第一集的原话" in head and "第二集的原话" not in head, (
        "第一个槽位读到了别的集的台词"
    )
    assert "第二集的原话" in tail and "第一集的原话" not in tail, (
        "第二个槽位读到了别的集的台词"
    )
    assert "第1集" in head and "第2集" in tail, (
        "跨集时间轴上槽位不报集名，等于没报区间——模型无从判断相邻两槽是不是同一条线"
    )


def test_a_slot_whose_episode_is_missing_from_the_material_raises(llm: Any) -> None:
    """缺键 ≠「这一集没有台词」：静默当成没台词会让编剧写出一段什么都不说的解说。

    `_slot_block` 本来就有"该区间无台词转写"这一支（素材事实，合法，见上面那条
    `test_slot_without_transcript_forbids_invention`），所以缺键必须走**另一条**路。
    `match` 只写到「槽位 full-2：集 ep2」为止，不写后半句：`dialogue_of` 与 `label_of`
    各有一句自己的消息，写死后半句会让这条用例绑死"哪个查找先抛"，而两者都抛才对。
    两条消息各自由 `test_casting.py` 钉住。
    """
    plan, material = _two_episode_plan()
    del material["ep2"]
    llm.queue = [_lines()]
    with pytest.raises(ValueError, match=r"槽位 full-2：集 ep2"):
        copywriter.write_plan_copy(
            plan, material, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
        )
    assert llm.calls == [], "缺料就该在发请求之前拦住，不该先付一次成稿"


_FLOOR = "【解说基本功——写每一句时都成立】\n只准写短句。"


def _copy(**prompts: str) -> str:
    FakeLlm.calls = []
    FakeLlm.systems = []
    FakeLlm.queue = [_lines()]
    copywriter.write_plan_copy(
        _plan(), _MATERIAL, {**_SETTINGS, **prompts}, mode_label=_MODE_LABEL, angle_block=""
    )
    return FakeLlm.systems[0]


def test_copy_prompt_requires_complete_scene_bound_sentences(llm: Any) -> None:
    system = _copy()
    assert "完整口播句" in system
    assert "四字标签或半截残句" in system
    assert "现场细节或人物反应" in system
    assert "换序复读同一事实" in system
    assert "固定 CTA 模板" in system


def test_default_copy_prompt_carries_the_floor(llm: Any) -> None:
    assert "【解说基本功——写每一句时都成立】" in _copy()


def test_floor_override_reaches_the_copy_prompt(llm: Any) -> None:
    """基本功卡是编剧与填词共用的：导入期把文本拼死，这张卡对填词就是死的。"""
    system = _copy(**{"prompt.scriptwriter_fundamentals": _FLOOR})
    assert "只准写短句。" in system
    assert "悬念管理" not in system


def test_copy_structure_override_replaces_only_the_structure(llm: Any) -> None:
    system = _copy(**{"prompt.copywriter_system": "只回 JSON。"})
    assert system.startswith("只回 JSON。")
    assert "lines 必须覆盖全部槽位" not in system
    assert "【解说基本功——写每一句时都成立】" in system


def test_network_failure_backs_off_before_retry(
    llm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """网络类失败（LlmUnavailable）重试前退避——端点停顿是分钟级的，背靠背重试
    只会再撞一次（2026-10-06 真机：连续两波停顿把内心独白整条报废）。"""
    slept: list[float] = []
    monkeypatch.setattr(copywriter.time, "sleep", slept.append)
    monkeypatch.setattr(copywriter, "_COPY_RETRY_BACKOFF_S", (15.0, 30.0))
    llm.queue = [LlmUnavailable("网关停顿"), {"lines": []}]
    with pytest.raises(ValueError, match="未产出合格文案"):
        copywriter.write_plan_copy(
            _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
        )
    assert slept == [15.0], "网络类失败重试前应退避 _COPY_RETRY_BACKOFF_S[0]"


def test_format_failure_does_not_back_off(
    llm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """格式类失败（模型手滑）是模型行为不是端点行为：立即重问，不退避。"""
    slept: list[float] = []
    monkeypatch.setattr(copywriter.time, "sleep", slept.append)
    llm.queue = [{"lines": []}]
    with pytest.raises(ValueError, match="未产出合格文案"):
        copywriter.write_plan_copy(
            _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
        )
    assert slept == [], "格式类失败不该退避"


def test_json_parse_failure_feeds_contract_and_skips_backoff(
    llm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型直接回散文（LlmResponseFormatError）：不退避，下一轮带 JSON 契约重问，
    且不把异常里的散文 head 拼进反馈。"""
    slept: list[float] = []
    monkeypatch.setattr(copywriter.time, "sleep", slept.append)
    prose_marker = "二十万高定西装五万的表"
    llm.queue = [
        LlmResponseFormatError(f"未返回有效 JSON（输出开头：{prose_marker}）"),
        _lines(),
    ]

    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )

    assert slept == [], "JSON 格式错误不是网络停顿，不应退避"
    assert plan.planner == "llm_script"
    assert len(FakeLlm.calls) == 2
    second_prompt = FakeLlm.calls[1]
    assert "只输出一个 JSON 对象" in second_prompt
    assert prose_marker not in second_prompt, "不得把模型散文原文喂回"


# ------------------------------------------------- 收尾不再强制 CTA（2026-12-08）


def _bad_closing_lines() -> dict[str, Any]:
    lines = _lines()
    lines["lines"][3]["text"] = "锅一脱修为当场解封，这笔账往下看只会越算越狠"
    return lines


def test_closing_without_cta_is_left_alone(llm: Any) -> None:
    """收尾没写「看全集」也不再补写：CTA 非必须，靠剧情留人。

    2026-12-08 业主裁决撤掉旧兜底——它会把自然收尾改写成模板口播。
    """
    llm.queue = [_bad_closing_lines()]
    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert len(llm.calls) == 1, "不再发起收尾定向重写"
    assert "看全集" not in plan.narration_texts[-1].text
    assert plan.narration_texts[-1].text == "锅一脱修为当场解封，这笔账往下看只会越算越狠"
    assert plan.planner == "llm_script"


def test_closing_with_cta_keeps_it_as_written(llm: Any) -> None:
    """模型自己写了导看就原样保留，代码不介入。"""
    lines = _lines()
    lines["lines"][3]["text"] = "这笔账怎么算清？点击左下角看全集"
    llm.queue = [lines]
    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert len(llm.calls) == 1
    assert "看全集" in plan.narration_texts[-1].text


# ---- 跨槽整句复读硬闸（v0.2.5 7.2 实锤：mono「被看的，就是我」×2）----


def test_reject_duplicate_lines_flags_cross_slot_repeat() -> None:
    filled = {"mono-1": "被看的就是我。", "mono-2": "被看的就是我"}
    with pytest.raises(ValueError, match="整句复读"):
        copywriter._reject_duplicate_lines(filled)


def test_reject_duplicate_lines_passes_distinct_lines() -> None:
    filled = {"mono-1": "被看的就是我。", "mono-2": "麦克风在我手里。"}
    copywriter._reject_duplicate_lines(filled)  # 不抛=通过


# ---- T0-2：末轮元叙述/复读带批注接受（缺槽仍拒，见 test_missing_slot_raises）----


def test_final_round_metanarrative_is_accepted_and_audited(llm: Any) -> None:
    """末轮仍有元叙述不再整条拒稿：收下原文，终稿审查落 COPY_NO_METANARRATIVE。

    前一轮严格闸仍触发重试（_ATTEMPTS=2），故 LLM 被问两次。
    """
    payload = _lines()
    payload["lines"][0]["text"] = "镜头给到赵狂当众羞辱陆家"
    llm.queue = [payload]  # 单元素队列：两轮返回同一稿

    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )

    assert len(llm.calls) == 2, "首轮严格拒绝后应重试一次，末轮才宽容接受"
    by_id = {text.id: text.text for text in plan.narration_texts}
    assert "镜头" in by_id["full-1"], "放行稿保留模型原文，不被静默删改"
    assert any(
        row["rule_id"] == "COPY_NO_METANARRATIVE" for row in plan.defects
    ), "放行稿必须在终稿审查里留下元叙述记录（带批注接受）"


def test_final_round_duplicate_lines_are_accepted(llm: Any) -> None:
    """末轮整句复读同样放行，不再让整个模式 K 条因一句重复全灭。"""
    payload = _lines()
    payload["lines"][1]["text"] = payload["lines"][0]["text"]
    llm.queue = [payload]

    plan = copywriter.write_plan_copy(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )

    assert len(llm.calls) == 2
    by_id = {text.id: text.text for text in plan.narration_texts}
    assert by_id["full-1"] == by_id["full-2"]


def test_rewrite_prompt_states_outcome_not_micro_steps() -> None:
    """重写给结果目标，不给逐句操作清单：少约束，让模型自己选修法。"""
    plan = _plan()
    _, user = copywriter.build_copy_request(
        plan,
        _MATERIAL,
        _SETTINGS,
        mode_label=_MODE_LABEL,
        angle_block="",
        rewrite_notes="观众闭卷复述：小雨把钱给了洛依",
    )
    assert "重写目标" in user
    assert "谁、要什么、钱/物从谁到谁" in user
    assert "此刻还悬着什么" in user


# ---- 画面轨进提示词（2026-12-08：VL 给全九模式用，无 VL 时逐字节不变）----


def _frames(pairs: list[tuple[float, str, str, int]], *, paradox: tuple[float, ...] = ()) -> tuple:
    """[(t, 景别, 情绪, 视觉分)] → EpisodeMaterial.frames 形状。"""
    return tuple(
        {
            "t": t,
            "shot": shot,
            "scene": "室内客厅",
            "people": "黑发女性",
            "action": "对坐交谈",
            "mood": mood,
            "watch_score": score,
            "hook_strategy": "视觉悖论" if t in paradox else "无",
        }
        for t, shot, mood, score in pairs
    )


def _material_with(frames: tuple) -> casting.MaterialByEpisode:
    return {
        "ep1": casting.EpisodeMaterial(number=1, asr=_SEGMENTS, frames=frames)
    }


def test_copy_request_carries_top_frames_only_in_opening_slot() -> None:
    """有画面轨：全集「最抓人的三帧」只进开场槽，后续槽只留本区间实据。

    信息只给用得上的那个角色——这和「全片冲突原话只给开场槽」是同一条纪律。
    给每个槽都塞全集概览，等于请每个槽把好画面都写一遍：2026-12-08 实测这样
    会让 user 提示词 +44%、长句硬伤 2→6 条（整集 top8 全倒的那版）。
    """
    frames = _frames(
        [(2.0, "特写", "悲伤", 8), (20.0, "中景", "紧张", 6), (48.0, "特写", "绝望", 9)]
    )
    _, user = copywriter.build_copy_request(
        _plan(), _material_with(frames), _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert user.count("这一集最抓人的三帧") == 1, "概览只出现在开场槽"
    assert "只作参照" in user
    assert "48.0s" in user


def test_episode_top_frames_caps_at_three() -> None:
    """每集最多三条：六条高分帧也只取前三条（防提示词被素材撑爆）。"""
    frames = _frames([(float(t), "中景", "紧张", 9) for t in range(0, 60, 10)])
    lines = copywriter._episode_top_frames_block(_material_with(frames), "ep1")
    assert len(lines) == 3


def test_copy_request_without_frames_stays_text_only() -> None:
    """无画面轨：概览块不出现——分档语义，没跑 VL 的库提示词与之前逐字节一致。"""
    _, user = copywriter.build_copy_request(
        _plan(), _MATERIAL, _SETTINGS, mode_label=_MODE_LABEL, angle_block=""
    )
    assert "这一集最抓人的三帧" not in user
    assert "每集视觉冲击力最高" not in user
    assert "画面怎么写" not in user, "无帧不给景别写法提示，避免空话占位"
    assert "该区间无画面轨" in user, "逐槽位那行保持不变（旧行为）"


def test_slot_hint_lands_emotion_on_face_when_best_frame_is_closeup() -> None:
    """最强帧是特写：提示把情绪落到脸或手上，别摊开写整间屋子（竖屏取景框小）。"""
    frames = _frames([(1.0, "特写", "悲伤", 9), (3.0, "中景", "悲伤", 5)])
    hint = copywriter._visual_slot_hint(list(frames))
    assert "脸或手上" in hint
    assert "整间屋子" in hint
    assert "15–25 字" in hint, "只写「念得完」没用，给数字才会真的拆句"
    assert "两个动作" in hint, "长句的病根是一个句子塞两个动作"


def test_slot_hint_stays_quiet_on_average_frames() -> None:
    """过场帧（视觉分 5-6）不给景别提示：没什么可写的，提示只会占位。"""
    frames = _frames([(1.0, "特写", "平静", 5), (3.0, "特写", "平静", 6)])
    assert copywriter._visual_slot_hint(list(frames)) == ""


def test_slot_hint_warns_that_wide_shots_read_empty_on_phone() -> None:
    """全是大景别：提示写人物动作，不描写空间——竖屏里远景发空。"""
    frames = _frames([(1.0, "全景", "平静", 8), (3.0, "远景", "平静", 7)])
    hint = copywriter._visual_slot_hint(list(frames))
    assert "远景发空" in hint


def test_slot_hint_tracks_mood_shift_inside_the_slot() -> None:
    """同槽内情绪有变化：按变化写，别一路同一个状态。"""
    frames = _frames([(1.0, "中景", "平静", 5), (3.0, "特写", "震惊", 8)])
    hint = copywriter._visual_slot_hint(list(frames))
    assert "平静" in hint and "震惊" in hint
    assert "变化" in hint


def test_slot_hint_is_empty_without_frames() -> None:
    assert copywriter._visual_slot_hint([]) == ""
