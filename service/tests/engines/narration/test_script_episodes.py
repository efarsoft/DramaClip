"""跨集剧本编排：多集转写输入 → 带集号剧本 → 跨集时间轴。"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import scriptwriter
from dramaclip.engines.narration.models import StrategySpec
from dramaclip.engines.narration.pipeline import build_from_script_episodes


class FakeLLM:
    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.prompts: list[str] = []

    def chat_json(self, _system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.prompts.append(user)
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def _payload() -> dict[str, Any]:
    return {
        "hook": "开场钩子",
        "segments": [
            {"episode": 1, "start": 1.0, "end": 10.0, "text": "第一集铺垫"},
            {"episode": 2, "start": 5.0, "end": 15.0, "text": "第二集反转"},
            {"episode": 9, "start": 1.0, "end": 8.0, "text": "不存在的集"},
        ],
        "cta": "点我看结局",
    }


_EPISODE_INPUTS = [
    {
        "number": 1,
        "duration": 100.0,
        "segments": [{"start": 1.0, "end": 10.0, "text": "第一集铺垫"}],
    },
    {
        "number": 2,
        "duration": 90.0,
        "segments": [{"start": 5.0, "end": 15.0, "text": "第二集反转"}],
    },
]


def test_write_script_episodes_multi() -> None:
    fake = FakeLLM(_payload())
    script = scriptwriter.write_script_episodes(
        fake, _EPISODE_INPUTS,
        angle_block="",
        project_name="剧",
    min_segments=2,
    )

    episodes = [segment.episode for segment in script.segments]
    assert episodes == [1, 2]  # 未知集号（9）被丢弃
    assert "【第1集】" in fake.prompts[0] and "【第2集】" in fake.prompts[0]
    assert "跨集叙事要求" in fake.prompts[0]


def test_write_script_episodes_empty_transcript_raises() -> None:
    fake = FakeLLM(_payload())
    empty = [{"number": 1, "duration": 60.0, "segments": []}]
    with pytest.raises(ValueError, match="无米下锅"):
        scriptwriter.write_script_episodes(
            fake, empty,
            angle_block="",
            project_name="剧",
        min_segments=2,
        )



def _asr(spans: list[tuple[float, float]]) -> list[AsrSegment]:
    return [
        AsrSegment(start=start, end=end, text=f"台词{index}")
        for index, (start, end) in enumerate(spans)
    ]


def test_build_from_script_episodes_spans_multiple_sources() -> None:
    script = scriptwriter.Script(
        hook="钩子",
        segments=[
            scriptwriter.ScriptSegment(episode=1, start=2.0, end=12.0, text="第一集解说"),
            scriptwriter.ScriptSegment(episode=2, start=3.0, end=13.0, text="第二集解说"),
        ],
        cta="点我看结局",
    )
    episode_map = {
        1: ("ep-a", _asr([(0.0, 20.0)])),
        2: ("ep-b", _asr([(0.0, 30.0)])),
    }
    durations = {1: 100.0, 2: 90.0}
    plan = build_from_script_episodes(episode_map, durations, script, StrategySpec())

    assert plan.planner == "llm_script"
    assert [seg.episode_id for seg in plan.timeline] == ["ep-a", "ep-a", "ep-b", "ep-b"]
    # 钩子挂第一段所在集；解说字幕与 narration_texts 一一对应
    assert plan.timeline[0].subtitle_text == "钩子"
    assert len(plan.narration_texts) == 4
    # 段→文案的 id 接线：剧本链的文案是成稿，故不能用 conftest.assert_slots_paired
    # （它还断言 `not text.text`）。少了这行，删掉钩子/正文/CTA 三处 narration_id= 全绿，
    # 而回填层只认 id——届时每条剧情解说方案都在配音期炸「编排自相矛盾」，模式等于死了。
    assert [seg.narration_id for seg in plan.timeline] == [t.id for t in plan.narration_texts]


def test_build_clamps_to_episode_duration() -> None:
    script = scriptwriter.Script(
        hook="钩子",
        segments=[
            scriptwriter.ScriptSegment(episode=2, start=80.0, end=120.0, text="解说一"),
            scriptwriter.ScriptSegment(episode=2, start=120.0, end=160.0, text="解说二"),
        ],
        cta="",
    )
    episode_map = {2: ("ep-b", _asr([(80.0, 120.0)]))}
    plan = build_from_script_episodes(episode_map, {2: 90.0}, script, StrategySpec())
    for segment in plan.timeline:
        assert segment.end <= 95.0  # 集时长 90s + 5s 容差内


def test_prompt_keeps_raw_segments_by_episode() -> None:
    """转写逐段原样提交（不合并）：每段一行「开始-结束 台词」，按集分组。"""
    fake = FakeLLM({
        "hook": "钩子",
        "segments": [
            {"episode": 1, "start": 0.0, "end": 1.0, "text": "解说一"},
            {"episode": 1, "start": 1.0, "end": 2.0, "text": "解说二"},
        ],
        "cta": "",
    })
    inputs = [
        {
            "number": 1,
            "duration": 60.0,
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "據最新消息"},
                {"start": 1.0, "end": 2.0, "text": "昨日發生在"},
                {"start": 2.0, "end": 4.0, "text": "京海大道的實車連撞"},
            ],
        }
    ]
    scriptwriter.write_script_episodes(
        fake, inputs,
            angle_block="",
            project_name="剧",
    min_segments=2,
    )

    user = fake.prompts[0]
    assert "【第1集】" in user
    assert "00:00-00:01 據最新消息" in user
    assert "00:01-00:02 昨日發生在" in user
    assert "00:02-00:04 京海大道的實車連撞" in user


def test_near_adjacent_segments_bridge_without_stutter() -> None:
    """#3 跳帧修复（编排层）：同集近邻段（间隔 <1s）贴合为连续播放，消除微跳跃。

    转写区间**故意离剧本切点 1.5s 以上**：否则 `snap` 会自己把 6.03 吸附到 5.5，
    贴合与否都得到同一个 0 间隔，这条用例就变成永真——上一版正是栽在这里。
    回填那一层的同一不变量由 `test_backfill_timeline.py` 守。
    """
    script = scriptwriter.Script(
        hook="钩子",
        segments=[
            scriptwriter.ScriptSegment(
                episode=1, start=0.08, end=5.58, text="第一段解说文案超过时长"
            ),
            scriptwriter.ScriptSegment(
                episode=1, start=6.03, end=13.155, text="第二段解说文案也超过时长"
            ),
        ],
        cta="点我看结局",
    )
    episode_map = {1: ("ep-a", _asr([(0.0, 1.0)]))}
    durations = {1: 100.0}
    plan = build_from_script_episodes(episode_map, durations, script, StrategySpec())

    same_ep = [
        (round(seg.start, 2), round(seg.end, 2))
        for seg in plan.timeline
        if seg.episode_id == "ep-a"
    ]
    for (_prev_start, prev_end), (next_start, _next_end) in pairwise(same_ep):
        gap = round(next_start - prev_end, 2)
        assert gap == 0.0, f"近邻段出现 {gap}s 微跳跃（应为连续衔接）"
    # 6.03 没有被吸附、也没被留在原地：它被拉回上一段的结尾 5.58
    assert same_ep[2] == (5.58, 13.15), f"贴合落点不对：{same_ep[2]}"


# ---- 镜头切点外扩吸附：剪口落在换镜头处，画面不撕裂 ----
# 布局：钩子+首段垫在时间轴头部，断言集中在第二段（timeline[2]）。


def _two_on_ep1(
    first: scriptwriter.ScriptSegment, second: scriptwriter.ScriptSegment
) -> scriptwriter.Script:
    return scriptwriter.Script(hook="钩子", segments=[first, second], cta="")


def test_scene_cut_snapping_expands_edges_outward() -> None:
    """start 前扩、end 后扩到镜头切点：只加画面余地不吞内容。"""
    plan = build_from_script_episodes(
        {1: ("ep-a", _asr([(0.0, 20.0)]))},
        {1: 100.0},
        _two_on_ep1(
            scriptwriter.ScriptSegment(episode=1, start=0.5, end=2.0, text="甲"),
            scriptwriter.ScriptSegment(episode=1, start=4.5, end=14.5, text="乙"),
        ),
        StrategySpec(),
        scene_cuts={1: [3.9, 8.0, 15.1]},
    )

    assert (plan.timeline[2].start, plan.timeline[2].end) == (3.9, 15.1)


def test_without_scene_cuts_behavior_unchanged() -> None:
    """切点缺失（旧库）：退回纯台词吸附，原值返回不编造。"""
    plan = build_from_script_episodes(
        {1: ("ep-a", _asr([(0.0, 20.0)]))},
        {1: 100.0},
        _two_on_ep1(
            scriptwriter.ScriptSegment(episode=1, start=0.5, end=2.0, text="甲"),
            scriptwriter.ScriptSegment(episode=1, start=4.5, end=14.5, text="乙"),
        ),
        StrategySpec(),
    )

    assert (plan.timeline[2].start, plan.timeline[2].end) == (4.5, 14.5)


def test_scene_snap_never_crosses_previous_end() -> None:
    """前扩不许越过同集上一段的结尾：那会造出画面重播（立案③的形状）。"""
    plan = build_from_script_episodes(
        {1: ("ep-a", _asr([(0.0, 20.0)]))},
        {1: 100.0},
        _two_on_ep1(
            scriptwriter.ScriptSegment(episode=1, start=0.5, end=5.0, text="第一段"),
            scriptwriter.ScriptSegment(episode=1, start=6.1, end=14.0, text="第二段"),
        ),
        StrategySpec(),
        scene_cuts={1: [5.5, 14.0]},  # 5.5 在第二段开口 6.1 的前扩窗内，但在上一段结尾之前
    )

    body2 = plan.timeline[2]
    assert body2.start >= plan.timeline[1].end, "前扩越过上一段结尾=画面重播"


def test_joint_on_shot_cut_prefers_cut_over_fade() -> None:
    """接缝正落在镜头切点上：画面自身在换镜头，硬切比叠 fade 干净。"""
    plan = build_from_script_episodes(
        {1: ("ep-a", _asr([(0.0, 20.0)]))},
        {1: 100.0},
        _two_on_ep1(
            scriptwriter.ScriptSegment(episode=1, start=0.5, end=2.0, text="甲"),
            scriptwriter.ScriptSegment(episode=1, start=8.0, end=14.0, text="乙"),
        ),
        StrategySpec(),
        scene_cuts={1: [8.0, 14.0]},  # 8.0 正是第二段的开口
    )

    assert plan.timeline[2].transition == "cut", "接缝在换镜头处应硬切而不是 fade"


class _SeqLLM:
    """按序返回多稿的假客户端：审内联重掷链路用。"""

    def __init__(self, payloads: list[Any]) -> None:
        self.payloads = list(payloads)
        self.prompts: list[str] = []

    def chat_json(self, _system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.prompts.append(user)
        return self.payloads.pop(0)


def test_audit_hard_reroll_carries_prompt_quotes() -> None:
    """硬规则未过 → 带 prompt 原句重掷；次稿过审即收（audit_hard 生效路径）。

    首稿正文带句中元叙述（FUND_NO_METANARRATIVE 硬规则）；重掷问句必须锚定
    该规则的 prompt 原句。钩子空泛形态已按 D3 降为 soft，不再触发重掷。
    """
    bad_segments = [
        {"episode": 1, "start": 1.0, "end": 10.0, "text": "他在镜头里转身"},
        {"episode": 2, "start": 5.0, "end": 15.0, "text": "后续展开"},
    ]
    good_segments = [
        {"episode": 1, "start": 1.0, "end": 10.0, "text": "铺垫与反转"},
        {"episode": 2, "start": 5.0, "end": 15.0, "text": "后续展开"},
    ]
    bad = {"hook": "三千两黄金失踪那夜，账房死在了库房门口", "segments": bad_segments, "cta": ""}
    good = {"hook": "三千两黄金失踪那夜，账房死在了库房门口", "segments": good_segments, "cta": ""}
    fake = _SeqLLM([bad, good])
    script = scriptwriter.write_script_episodes(
        fake,
        _EPISODE_INPUTS,
        angle_block="",
        project_name="剧",
        min_segments=1,
        audit_hard=True,
    )
    assert script.hook == good["hook"], "次稿过审即收"
    assert len(fake.prompts) == 2, "重掷恰好一次，不做无谓的第三次尝试"
    assert "上一稿违反了这些硬规则" in fake.prompts[1], "重掷问句点名违规"
    assert "禁元叙述" in fake.prompts[1], "注入的是 prompt 原句（规则锚定）"


def test_sanitize_keeps_model_narrative_order_across_episodes() -> None:
    """跨集叙事序是母题结构卡的落地机制（先扬后揭＝开场挂后集画面）：
    清洗只钳集内区间，不得把跨集顺序重排回集号升序——全局排序曾把
    非线序骨架的母题静默塌回顺叙。"""
    script = {
        "hook": "爆点前置",
        "segments": [
            {"episode": 2, "start": 5.0, "end": 15.0, "text": "巅峰一幕"},
            {"episode": 1, "start": 1.0, "end": 11.0, "text": "铺垫"},
            {"episode": 2, "start": 20.0, "end": 30.0, "text": "揭晓"},
        ],
        "cta": "点击左下角看全集",
    }
    result, clamped = scriptwriter._sanitize_episodes(script, {1: 120.0, 2: 120.0})
    assert result is not None and clamped == 0
    assert [(s.episode, s.start, s.end) for s in result.segments] == [
        (2, 5.0, 15.0),
        (1, 1.0, 11.0),
        (2, 20.0, 30.0),
    ], "模型给的叙事序必须原样保留"


def test_sanitize_still_clamps_within_episode_by_start_order() -> None:
    """集内推挤语义不变：同集段按起点排序钳制（游标只看集内前段）。"""
    script = {
        "hook": "铺垫",
        "segments": [
            {"episode": 1, "start": 5.0, "end": 15.0, "text": "后段先到"},
            {"episode": 1, "start": 1.0, "end": 12.0, "text": "前段后到"},
        ],
        "cta": "点击左下角看全集",
    }
    result, clamped = scriptwriter._sanitize_episodes(script, {1: 120.0})
    assert result is not None
    starts = sorted((s.start, s.end) for s in result.segments)
    assert starts[0] == (1.0, 12.0), "起点 1.0 的段钳制不受模型顺序影响"
    assert starts[1][0] >= 12.0, "后段的起点仍被集内游标推挤到前段尾之后"
    assert clamped >= 1


def test_highlight_segment_breathes_original_sound() -> None:
    """W8 强拍留白：highlight 句窗尾追加原声直通段（旁白停剧情声透出），
    非强拍句不设位；留白被集尾/下窗约束自然让位。"""
    from dramaclip.engines.narration.scriptwriter import Script, ScriptSegment

    script = Script(
        hook="开场钩子一句话",
        segments=[
            ScriptSegment(episode=1, start=8.0, end=12.0, text="强拍句台词", highlight=True),
            ScriptSegment(episode=1, start=20.0, end=26.0, text="普通句不设位"),
        ],
        cta="",
    )
    asr = [
        AsrSegment.model_validate({"start": 1.0, "end": 5.0, "text": "x"}),
        AsrSegment.model_validate({"start": 8.0, "end": 12.0, "text": "y"}),
        AsrSegment.model_validate({"start": 20.0, "end": 26.0, "text": "z"}),
    ]
    plan = build_from_script_episodes(
        {1: ("ep1", asr)},
        {1: 60.0},
        script,
        StrategySpec(platform="douyin"),
    )
    originals = [seg for seg in plan.timeline if seg.audio == "original"]
    assert len(originals) == 1, "只有 highlight 句带原声呼吸窗"
    breath = originals[0]
    narr = [seg for seg in plan.timeline if seg.audio == "narration"]
    breath_prev_end = max(
        (seg.end for seg in narr if seg.start < breath.start), default=0.0
    )
    assert breath.start == pytest.approx(breath_prev_end)
    assert 0.8 <= breath.end - breath.start <= 1.5 + 0.01
    # 下一句不倒退：呼吸窗之后的旁白段起点不早于呼吸尾
    after = [seg for seg in narr if seg.start >= breath.end - 0.01]
    assert after, "呼吸窗后仍有旁白段"
