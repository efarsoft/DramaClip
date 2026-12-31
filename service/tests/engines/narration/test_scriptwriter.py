"""跨集编剧：LLM 输出清洗、逐集裁剪、重试与失败即抛。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from dramaclip.engines.narration import scriptwriter
from dramaclip.engines.narration.scriptwriter import Script, write_script_episodes
from dramaclip.engines.semantic.llm_client import LlmResponseFormatError

_VALID_PAYLOAD: dict[str, Any] = {
    "hook": "开场钩子",
    "segments": [
        {"episode": 1, "start": 1.0, "end": 10.0, "text": "第一段解说"},
        {"episode": 1, "start": 10.0, "end": 20.0, "text": "第二段解说"},
        {"episode": 2, "start": 5.0, "end": 15.0, "text": "第三段解说"},
    ],
    "cta": "点我看完结",
}

_EPISODES: list[dict[str, Any]] = [
    {
        "number": 1,
        "duration": 40.0,
        "segments": [
            {"start": 1.0, "end": 10.0, "text": "台词一"},
            {"start": 10.0, "end": 40.0, "text": "台词二"},
        ],
    },
    {
        "number": 2,
        "duration": 60.0,
        "segments": [{"start": 5.0, "end": 20.0, "text": "台词三"}],
    },
]


class FakeLLM:
    """按脚本返回/抛出，模拟 LLM 行为。"""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls = 0
        self.systems: list[str] = []
        self.users: list[str] = []

    def chat_json(
        self, system: str, user: str, temperature: float = 0.3, **_k: Any
    ) -> dict[str, Any]:
        # 单元素脚本视为"每次都返回该结果"（write_script_episodes 内部会重试一次）
        self.calls += 1
        self.systems.append(system)
        self.users.append(user)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item


def _run(llm: FakeLLM) -> Script:
    return write_script_episodes(
        llm,
        _EPISODES,
        project_name="测试剧",
        angle_block="",
    min_segments=2,
    )



def test_valid_payload_returns_sanitized_script() -> None:
    llm = FakeLLM([dict(_VALID_PAYLOAD)])
    script = _run(llm)
    assert [segment.text for segment in script.segments] == [
        "第一段解说",
        "第二段解说",
        "第三段解说",
    ]
    assert [segment.episode for segment in script.segments] == [1, 1, 2]
    assert script.hook == "开场钩子" and script.cta == "点我看完结"
    assert llm.calls == 1


def test_narrative_order_kept_while_in_episode_clamping_still_bites() -> None:
    """跨集叙事序是母题结构卡的落地机制（先扬后揭＝开场挂后集画面）：
    清洗保留模型给的顺序，不做跨集重排；集内游标钳制照常按起点序生效。
    （旧实现按 (集号,起点) 全局排序，把非线序骨架静默塌回顺叙——已裁决拆除。）"""
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {"episode": 2, "start": 8.0, "end": 15.0, "text": "开场挂后集画面"},
            {"episode": 1, "start": 1.0, "end": 22.0, "text": "前集铺垫"},
            {"episode": 2, "start": 20.0, "end": 30.0, "text": "回到后集揭晓"},
        ],
    )
    script = _run(FakeLLM([payload]))
    assert [(s.episode, s.start, s.end) for s in script.segments] == [
        (2, 8.0, 15.0),
        (1, 1.0, 22.0),
        (2, 20.0, 30.0),
    ], "模型叙事序原样保留，钳制不改写顺序"


def test_in_episode_overlap_still_trimmed_by_cursor() -> None:
    """同集内乱序提交：区间按起点序游标钳制（重叠被裁），模型序不救区间。"""
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {"episode": 1, "start": 20.0, "end": 30.0, "text": "乱序段"},
            {"episode": 1, "start": 1.0, "end": 22.0, "text": "覆盖段"},
            {"episode": 2, "start": 8.0, "end": 15.0, "text": "另一集不受第一集游标影响"},
        ],
    )
    script = _run(FakeLLM([payload]))
    ep1 = [segment for segment in script.segments if segment.episode == 1]
    clamped = sorted((s.start, s.end) for s in ep1)
    assert clamped[0] == (1.0, 22.0), "起点 1.0 的段按起点序先钳"
    assert clamped[1][0] >= 22.0, "20.0 起的段被集内游标推挤到前段尾之后"
    ep2 = [segment for segment in script.segments if segment.episode == 2]
    assert ep2 and ep2[0].start == 8.0, "另一集不受第一集游标影响"


def test_out_of_bounds_clamped_to_episode_duration() -> None:
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {"episode": 1, "start": 1.0, "end": 10.0, "text": "正文一"},
            {"episode": 1, "start": 10.0, "end": 20.0, "text": "正文二"},
            {"episode": 1, "start": 30.0, "end": 99.0, "text": "越界段（尾部被裁到 40s）"},
        ],
    )
    script = _run(FakeLLM([payload]))
    assert len(script.segments) == 3, "未越界段原样保留"
    assert max(segment.end for segment in script.segments) <= 40.0


def test_invalid_json_raises() -> None:
    with pytest.raises(ValueError, match="未产出合法剧本"):
        _run(FakeLLM([ValueError("非法 JSON")]))


def test_too_few_segments_raises() -> None:
    """清洗后不足 `_MIN_SEGMENTS` 段：越界集号被丢光，等同没写。"""
    payload = dict(
        _VALID_PAYLOAD,
        segments=[{"episode": 9, "start": 1.0, "end": 10.0, "text": "集号不存在"}],
    )
    with pytest.raises(ValueError, match="未产出合法剧本"):
        _run(FakeLLM([payload]))


def test_retries_once_before_raising() -> None:
    llm = FakeLLM([ValueError("第一次失败"), dict(_VALID_PAYLOAD)])
    _run(llm)
    assert llm.calls == 2, "第一次失败必须重问一次"


@pytest.mark.parametrize(
    "payload",
    [
        {"hook": "", "segments": _VALID_PAYLOAD["segments"]},
        {"hook": "x", "segments": [{"episode": 1, "start": "abc", "end": 2, "text": "t"}] * 3},
        {"segments": [{"episode": 1, "start": 1.0, "end": 2.0, "text": "无钩子"}]},
    ],
)
def test_malformed_payloads_raise(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="未产出合法剧本"):
        _run(FakeLLM([payload]))


def test_no_transcript_raises() -> None:
    """所有集都没有转写：无米下锅要直说，不能返回 None 让上层以为是自己降级了。"""
    empty = [{"number": 1, "duration": 40.0, "segments": []}]
    with pytest.raises(ValueError, match="无米下锅"):
        write_script_episodes(
            FakeLLM([dict(_VALID_PAYLOAD)]), empty,
            project_name="测试剧",
        angle_block="",
        min_segments=2,
        )



def _system_sent(**prompts: str) -> str:
    llm = FakeLLM([dict(_VALID_PAYLOAD)])
    write_script_episodes(
        llm, _EPISODES, project_name="测试剧", angle_block="", prompts=prompts,
    min_segments=2,
    )

    return llm.systems[0]


def _user_sent(**prompts: str) -> str:
    llm = FakeLLM([dict(_VALID_PAYLOAD)])
    write_script_episodes(
        llm, _EPISODES, project_name="测试剧", angle_block="", prompts=prompts,
    min_segments=2,
    )

    return llm.users[0]


def test_system_carries_the_rules_the_sanitizer_enforces() -> None:
    """清洗层会整段丢掉重叠与越界的片段：规则不写进提示词，等于让模型盲写再默默吃掉。

    实测 n=8（真机 2 集 116 行）：103 段原始输出里 59 段漏了 episode（旧版格式示例
    本身就没这个字段），18 段的 start 越过第一集真实长度（最远写到 446s），
    清洗层最终丢弃 42 段——全被当成第一集的重叠段吃掉。
    """
    system = _system_sent()
    assert '"episode": 集号整数' in system, "格式示例漏掉 episode，模型照抄就缺字段"
    assert "互不重叠" in system, "未把清洗层的同集不重叠规则告诉模型"
    assert "该集上界" in system, "未把清洗层的时间上界告诉模型"


def test_user_block_points_at_the_band_instead_of_canceling_it() -> None:
    """同输入的自然实验：相隔 10 分钟的两次跑，「段数不设上限」措辞出 6 段，
    「正文 12-28 段」出更完整的冲突链。user 层再讲一遍「不设上限/由剧情需要决定」
    正好抵消掉 system 的段数区间。
    """
    user = _user_sent()
    assert "段数由剧情需要决定" not in user
    assert "段数随剧情需要" in user



def test_generation_prompt_prioritizes_scene_emotion_and_diversity() -> None:
    system = _system_sent()
    assert "连续的事件复述不超过四段" in system
    assert "不设固定段落配额" in system
    assert "不得只调换原句顺序" in system
    assert "人物要有当下欲望、顾虑或一丝矛盾" in system
    assert "cta 是可选项" in system, "CTA 非必填：提示词里要写清可选，不能写'必须'"
    assert "CTA 是否承接本段情绪" in system
    # 生成端钩子教学与评分端同构——「代入点+预期差」双条件
    assert "我站谁" in system and "凭什么" in system
    assert "只有冲突事件没有预期差" in system


def test_default_system_carries_both_layers() -> None:
    system = _system_sent()
    assert "【解说基本功——写每一句时都成立】" in system, "缺基本功层"
    assert "输出推广解说剧本 JSON" in system, "缺结构层"


def test_structure_override_replaces_only_the_structure() -> None:
    """换掉结构指令不该把基本功层一起带走：两层各自独立才可分别调。"""
    system = _system_sent(**{"prompt.scriptwriter_system": "只回 JSON。"})
    assert system.startswith("只回 JSON。")
    assert "输出推广解说剧本 JSON" not in system, "结构覆盖应只换结构层"
    assert "【解说基本功——写每一句时都成立】" in system


def test_floor_override_replaces_the_floor() -> None:
    """改基本功层必须真的换掉底线，而不是只换个标题、原文照旧跟在后面。"""
    system = _system_sent(
        **{"prompt.scriptwriter_fundamentals": "【解说基本功——写每一句时都成立】\n只准写短句。"}
    )
    assert "只准写短句。" in system
    assert "悬念管理" not in system


def test_saving_the_default_floor_verbatim_does_not_duplicate_it() -> None:
    """界面上「原样存回默认」是最常见的误操作：正文重复会让模型看到两份互相矛盾的底线。"""
    system = _system_sent(**{"prompt.scriptwriter_fundamentals": scriptwriter.FUNDAMENTALS})
    for token in ("【解说基本功——写每一句时都成立】", "人称二选一", "文风标杆"):
        assert system.count(token) == 1, token


def test_missing_episode_is_not_guessed_as_episode_one() -> None:
    """实测旧版 103 段里 59 段漏 episode，`episode: int = 1` 把第二集的段落悄悄塞回第一集：
    时间轴被钳到 192s 以内、后段整批判为重叠丢掉。多集输入下缺集号只能算不合格，不能猜。
    """
    payload = {
        "hook": "开场钩子",
        "segments": [
            {"episode": 1, "start": 1.0, "end": 10.0, "text": "第一段解说"},
            {"start": 5.0, "end": 15.0, "text": "漏了集号的第二段"},
        ],
        "cta": "点我看完结",
    }
    llm = FakeLLM([payload])
    with pytest.raises(ValueError, match="缺 episode"):
        _run(llm)
    assert llm.calls == 3, "不合格必须重试到上限（首次+2 次重试），一次不中就放弃等于白丢一遍"


def test_single_episode_may_omit_the_episode_field() -> None:
    """只有一集时集号没有歧义，不该为了格式洁癖把能用的剧本判死。"""
    payload = {
        "hook": "开场钩子",
        "segments": [
            {"start": 1.0, "end": 10.0, "text": "第一段解说"},
            {"start": 10.0, "end": 20.0, "text": "第二段解说"},
        ],
        "cta": "",
    }
    script = write_script_episodes(
        FakeLLM([payload]),
        [_EPISODES[0]],
        project_name="测试剧",
        angle_block="",
    min_segments=2,
    )

    assert [segment.episode for segment in script.segments] == [1, 1]


def test_trace_dumps_the_system_actually_sent(tmp_path) -> None:
    """留痕写默认值＝排查时看到的是假账：改了提示词却仍显示原生版本。"""
    llm = FakeLLM([dict(_VALID_PAYLOAD)])
    trace = tmp_path / "llm_script.json"
    write_script_episodes(
        llm, _EPISODES,
        project_name="测试剧",
        angle_block="",
        prompts={"prompt.scriptwriter_system": "只回 JSON。"},
        trace_path=trace,
    min_segments=2,
    )

    payload = json.loads(trace.read_text(encoding="utf-8"))
    assert payload["system"] == llm.systems[0]
    assert payload["system"].startswith("只回 JSON。")
    assert payload["user"] == llm.users[0]


# ------------------------------------------------------------- 清洗丢弃数可见化
# 实测真机剧本里清洗层吃掉 22-23% 的片段（未知集号、越界、重叠、空文案），
# 界面上一个数字都不见——方案看起来"就是这么长"。先做到可对账，不加硬门。

_DIRTY_PAYLOAD: dict[str, Any] = {
    "hook": "开场钩子",
    "segments": [
        {"episode": 1, "start": 1.0, "end": 10.0, "text": "第一段解说"},
        {"episode": 1, "start": 10.0, "end": 20.0, "text": "第二段解说"},
        {"episode": 2, "start": 5.0, "end": 15.0, "text": "第三段解说"},
        {"episode": 9, "start": 1.0, "end": 8.0, "text": "不存在的第九集"},
        {"episode": 1, "start": 20.0, "end": 30.0, "text": "   "},
    ],
    "cta": "点我看完结",
}


def test_clean_script_reports_no_drop() -> None:
    assert _run(FakeLLM([dict(_VALID_PAYLOAD)])).dropped_segments == 0


def test_sanitizer_drop_count_travels_with_the_script() -> None:
    """5 段进、3 段出：丢掉的 2 段（未知集号 + 空文案）必须是剧本上的一个数。"""
    script = _run(FakeLLM([dict(_DIRTY_PAYLOAD)]))
    assert [segment.text for segment in script.segments] == [
        "第一段解说", "第二段解说", "第三段解说",
    ]
    assert script.dropped_segments == 2


def test_drop_count_is_in_the_trace_too(tmp_path) -> None:
    trace = tmp_path / "llm_script.json"
    write_script_episodes(
        FakeLLM([dict(_DIRTY_PAYLOAD)]),
        _EPISODES,
        project_name="测试剧",
        angle_block="",
        trace_path=trace,
    min_segments=2,
    )

    attempt = json.loads(trace.read_text(encoding="utf-8"))["attempts"][-1]
    assert attempt["segments_kept"] == 3
    assert attempt["segments_dropped"] == 2


# ------------------------------------------------------------- 输出防御闭环（批次一 A2）
# 业界通行做法：「钳制到边界 + 重试注入格式强化 + 坏响应留痕」，
# 我们只有 pydantic 结构校验——LLM 幻觉时间戳只能等渲染期暴雷。


def test_negative_start_is_clamped_to_zero() -> None:
    """LLM 写出负数 start 是幻觉不是意图：钳到 0 保住这段，而不是留给渲染层去炸。"""
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {"episode": 1, "start": -5.0, "end": 10.0, "text": "负起点段"},
            {"episode": 1, "start": 10.0, "end": 20.0, "text": "第二段解说"},
        ],
    )
    script = _run(FakeLLM([payload]))
    assert script.segments[0].start == 0.0
    assert len(script.segments) == 2


def test_unknown_episode_duration_does_not_drop_everything() -> None:
    """集时长缺失（0）等于没有上界可钳：钳到 0 会把整批段落静默丢光，剧本直接判死。"""
    episodes = [
        {
            "number": 1,
            "duration": 0.0,
            "segments": [
                {"start": 1.0, "end": 10.0, "text": "台词一"},
                {"start": 10.0, "end": 20.0, "text": "台词二"},
            ],
        }
    ]
    payload = {
        "hook": "开场钩子",
        "segments": [
            {"episode": 1, "start": 1.0, "end": 10.0, "text": "第一段解说"},
            {"episode": 1, "start": 10.0, "end": 20.0, "text": "第二段解说"},
        ],
        "cta": "",
    }
    script = write_script_episodes(
        FakeLLM([payload]), episodes, project_name="测试剧", angle_block="",
    min_segments=2,
    )

    assert [(segment.start, segment.end) for segment in script.segments] == [
        (1.0, 10.0),
        (10.0, 20.0),
    ]


def test_retry_cap_is_three_attempts() -> None:
    """首次 + 最多 2 次重试：只试一次就把「网关抖一下」当成「模型写不出」。"""
    llm = FakeLLM([ValueError("非法 JSON")])
    with pytest.raises(ValueError, match="未产出合法剧本"):
        _run(llm)
    assert llm.calls == 3


def test_final_round_short_script_is_accepted_with_note(tmp_path) -> None:
    """T0-1：可解析但段数低于下限的稿，末轮不再丢弃，带 accepted_with_notes 返回。

    注意与 test_too_few_segments_raises 区分：那条是未知集号导致清洗后无有效集
    （结构异常，仍抛）；本条集号/时间合法，只是篇幅短，属可出片的软问题。
    """
    # 3 段能过 Script 的 schema 硬下限（min_length=2），但低于业务 floor=5：
    # 这才是「可解析但偏短」的软问题；1 段会在解析期 ValidationError，仍按结构失败抛。
    payload = dict(_VALID_PAYLOAD)
    trace = tmp_path / "llm_script_short.json"
    llm = FakeLLM([payload])

    script = write_script_episodes(
        llm,
        _EPISODES,
        project_name="测试剧",
        angle_block="",
        trace_path=trace,
        min_segments=5,
    )

    assert llm.calls == 3, "前两轮仍带原因重掷，第三轮（末轮）接受"
    assert len(script.segments) == 3
    attempts = json.loads(trace.read_text(encoding="utf-8"))["attempts"]
    assert any(
        "segments_below_floor:3<5" in note
        for note in attempts[-1].get("accepted_with_notes", [])
    )


def test_final_round_hard_audit_failure_is_accepted_with_notes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T0-1：末轮仍有 audit hard 违例：带 rule_id 批注接受，不抛「未产出合法剧本」。

    终稿落 plan.defects 由上层 script_driver._attach_defects 负责（另有测试），
    这里只钉 write 循环的末轮接受与 trace 批注。
    """
    from types import SimpleNamespace

    from dramaclip.engines.narration import audit as audit_mod

    fake_report = SimpleNamespace(
        findings=[
            SimpleNamespace(
                severity="hard",
                passed=False,
                rule_id="HARD_DEMO",
                prompt_quote="规则原句",
                location=None,
                message="违例",
                fix_hint=None,
            )
        ]
    )
    monkeypatch.setattr(audit_mod, "audit_script", lambda *_a, **_k: fake_report)

    trace = tmp_path / "llm_script_audit.json"
    llm = FakeLLM([dict(_VALID_PAYLOAD)])
    script = write_script_episodes(
        llm,
        _EPISODES,
        project_name="测试剧",
        angle_block="",
        trace_path=trace,
        min_segments=2,
        audit_hard=True,
    )

    assert llm.calls == 3
    assert len(script.segments) == 3
    attempts = json.loads(trace.read_text(encoding="utf-8"))["attempts"]
    assert "HARD_DEMO" in attempts[-1].get("accepted_with_notes", [])


def test_retry_prompt_appends_format_reinforcement() -> None:
    """重试不能原样重问：不追加格式强化指令，模型大概率原样再犯一遍。"""
    llm = FakeLLM([ValueError("非法 JSON"), dict(_VALID_PAYLOAD)])
    _run(llm)
    assert "格式强化" not in llm.users[0], "首次提问不该带强化指令"
    assert llm.users[1].startswith(llm.users[0]), "强化指令追加在原 prompt 末尾"
    assert "格式强化" in llm.users[1]
    assert "只输出 JSON" in llm.users[1]


def test_json_format_failure_does_not_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """JSON 解析失败虽是 LlmUnavailable 子类，但端点可达：不退避，按格式强化快速重试。"""
    slept: list[float] = []
    monkeypatch.setattr(scriptwriter.time, "sleep", slept.append)
    llm = FakeLLM([LlmResponseFormatError("未返回有效 JSON（输出开头：一篇散文）")])

    with pytest.raises(ValueError, match="未产出合法剧本"):
        _run(llm)

    assert llm.calls == 3
    assert slept == [], "格式错误不应走 15/30s 网络退避"
    assert "只输出 JSON" in llm.users[1], "第二轮应带格式强化"


def test_bad_raw_response_is_kept_in_trace(tmp_path) -> None:
    """结构校验失败时坏响应原文必须留痕：只记异常文案，排查时分不清模型到底写了什么。"""
    payload = dict(_VALID_PAYLOAD, hook="")  # min_length=1 → ValidationError
    trace = tmp_path / "llm_script.json"
    with pytest.raises(ValueError, match="未产出合法剧本"):
        write_script_episodes(
            FakeLLM([payload]),
            _EPISODES,
            project_name="测试剧",
            angle_block="",
            trace_path=trace,
        min_segments=2,
        )

    attempts = json.loads(trace.read_text(encoding="utf-8"))["attempts"]
    assert attempts[0]["raw"] == payload, "坏响应原文没进留痕"
    assert attempts[0]["error"].startswith("ValidationError")


def test_clamped_segments_are_counted_in_trace(tmp_path) -> None:
    """钳制是悄悄改数：留痕里必须能对上账，否则「剧本变短了」无从解释。"""
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {"episode": 1, "start": 1.0, "end": 10.0, "text": "正文一"},
            {"episode": 1, "start": 10.0, "end": 20.0, "text": "正文二"},
            {"episode": 1, "start": 30.0, "end": 99.0, "text": "越界段（尾部钳到 40s）"},
        ],
    )
    trace = tmp_path / "llm_script.json"
    write_script_episodes(
        FakeLLM([payload]),
        _EPISODES,
        project_name="测试剧",
        angle_block="",
        trace_path=trace,
    min_segments=2,
    )

    attempt = json.loads(trace.read_text(encoding="utf-8"))["attempts"][-1]
    assert attempt["segments_clamped"] == 1

def test_format_visual_tracks_renders_frames_per_episode() -> None:
    """有画面轨的集各拼一段（集号分组、帧一行）；无画面轨的集不出现（分档）。"""
    inputs = [
        {
            "number": 1,
            "visual_track": [
                {
                    "t": 2.12, "shot": "中景", "scene": "宫殿内厅",
                    "people": "帝王坐龙椅", "action": "拍案", "mood": "威严",
                },
                {"t": 6.35, "scene": "雪地", "people": "孤影", "action": "", "mood": ""},
            ],
        },
        {"number": 2, "visual_track": []},
    ]
    block = scriptwriter.format_visual_tracks(inputs)
    assert "【第1集·画面轨】" in block
    assert "2.1s 中景 宫殿内厅：帝王坐龙椅，拍案（威严）" in block
    assert "6.3s 雪地：孤影" in block
    assert "第2集" not in block
    assert "不得当台词或人名引用" in block, "名条/题字防泄漏约束随块下发"


def test_build_script_request_appends_visual_block() -> None:
    """画面轨块挂在台词转写之后；全剧无画面轨时整块缺席（不产空标题）。"""
    base = {
        "number": 1,
        "duration": 68.0,
        "segments": [{"start": 1.0, "end": 3.0, "text": "台词一句", "speaker": ""}],
    }
    with_track = [
        {
            **base,
            "visual_track": [
                {"t": 2.0, "scene": "大殿", "people": "帝王", "action": "拍案", "mood": "怒"}
            ],
        },
    ]
    system, user = scriptwriter.build_script_request(
        with_track, project_name="剧", angle_block="", style_directives=""
    )
    assert "画面轨" in user
    assert user.index("台词转写") < user.index("画面轨"), "块在台词之后"

    _, user_plain = scriptwriter.build_script_request(
        [base], project_name="剧", angle_block="", style_directives=""
    )
    assert "画面轨" not in user_plain



# ---- 3.1 哑段解说画布（v0.2.5）：无台词高光区间入剧本 prompt，解说照画面写 ----


def test_format_mute_canvas_renders_dialogue_free_spans() -> None:
    """台词补集 ∩ 帧证据 = 哑段画布条目：跨句边界、帧行带〔视觉N〕，集号分组。"""
    inputs = [
        {
            "number": 1,
            "duration": 12.0,
            "segments": [
                {"start": 1.0, "end": 3.0, "text": "台词一"},
                {"start": 8.0, "end": 10.0, "text": "台词二"},
            ],
            "visual_track": [
                {"t": 5.0, "watch_score": 9, "shot": "远景", "scene": "悬崖",
                 "people": "女主", "action": "坠崖慢镜", "mood": "惊悚"},
            ],
        },
        {
            # 全程有台词：无补集，不出现
            "number": 2,
            "duration": 6.0,
            "segments": [{"start": 0.0, "end": 6.0, "text": "全程台词"}],
            "visual_track": [{"t": 3.0, "watch_score": 9, "scene": "大殿"}],
        },
    ]
    block = scriptwriter.format_mute_canvas(inputs)
    assert "【第1集·无台词画面区间】" in block
    assert "- 3.0-8.0s（画面均分 9.0，无台词）" in block, f"跨句补集区间入池：{block}"
    assert "5.0s 〔视觉9〕远景 悬崖：女主，坠崖慢镜（惊悚）" in block
    assert "第2集" not in block, "无补集的集不出现"
    assert "禁止无中生有台词" in block, "照画面写的纪律随块下发"


def test_format_mute_canvas_requires_frame_evidence_and_min_len() -> None:
    """无帧的哑段（证据不足）与 <2s 的补集（闪了一下）都不入池；2s 整带帧照进。"""
    inputs = [
        {
            "number": 1,
            "duration": 12.0,
            "segments": [
                {"start": 2.0, "end": 2.5, "text": "短缝前句"},
                {"start": 4.0, "end": 9.0, "text": "长哑段后的台词"},
            ],
            "visual_track": [{"t": 1.0, "watch_score": 10, "shot": "特写", "scene": "空景"}],
        },
    ]
    block = scriptwriter.format_mute_canvas(inputs)
    # 补集三段：0-2（2s 整，帧在内→入池）/ 2.5-4（0.5s 过短）/ 9-12（3s 但无帧→证据不足）
    assert "- 0.0-2.0s（画面均分 10.0，无台词）" in block, f"2s 整带帧入池：{block}"
    assert "2.5-4.0s" not in block and "9.0-12.0s" not in block, (
        f"过短/无证据哑段不得入池：{block}"
    )


def test_build_script_request_appends_mute_block() -> None:
    """哑段块挂在画面轨之后；全剧无候选时整块缺席（不产空标题）。"""
    base = {
        "number": 1,
        "duration": 12.0,
        "segments": [
            {"start": 1.0, "end": 3.0, "text": "台词一句", "speaker": ""},
            {"start": 8.0, "end": 10.0, "text": "台词二句", "speaker": ""},
        ],
        "visual_track": [{"t": 5.0, "watch_score": 9, "scene": "悬崖", "people": "女主"}],
    }
    _, user = scriptwriter.build_script_request(
        [base], project_name="剧", angle_block="", style_directives=""
    )
    assert "无台词画面区间" in user
    assert user.index("画面轨") < user.index("无台词画面区间"), "哑段块在画面轨之后"

    all_dialogue = {
        "number": 1,
        "duration": 6.0,
        "segments": [{"start": 0.0, "end": 6.0, "text": "全程台词", "speaker": ""}],
        "visual_track": [{"t": 3.0, "watch_score": 9, "scene": "大殿"}],
    }
    _, user_plain = scriptwriter.build_script_request(
        [all_dialogue], project_name="剧", angle_block="", style_directives=""
    )
    assert "无台词画面区间" not in user_plain


def test_structure_prompt_declares_optional_highlight_and_emo() -> None:
    """剧本链与整篇线同有可选语气/强拍通道：不告诉模型字段存在，写稿永远不会产出。"""
    system = scriptwriter.system_prompt()
    assert '"highlight": true 可选' in system
    assert '"emo": "语气档，可选"' in system
    assert "【强拍与语气（都可选，拿不准就留空）】" in system
    assert "标了不加分，不标不扣分" in system


def test_script_segment_emo_is_normalized_and_highlight_is_kept() -> None:
    payload = dict(
        _VALID_PAYLOAD,
        segments=[
            {
                "episode": 1, "start": 1.0, "end": 10.0, "text": "第一段",
                "highlight": True, "emo": "愤怒",
            },
            {"episode": 1, "start": 10.0, "end": 20.0, "text": "第二段", "emo": "不存在的档"},
            {"episode": 2, "start": 5.0, "end": 15.0, "text": "第三段"},
        ],
    )
    script = _run(FakeLLM([payload]))
    assert [segment.emo for segment in script.segments] == ["angry", "", ""]
    assert [segment.highlight for segment in script.segments] == [True, False, False]


def test_highlights_are_clamped_to_cap_and_counted_in_trace(tmp_path) -> None:
    """模型全标强拍会让每段都停一拍：按句序只留前 4 个，裁剪数进留痕。"""
    segments = [
        {
            "episode": 1, "start": i * 5.0, "end": i * 5.0 + 4.0,
            "text": f"第{i}段", "highlight": True,
        }
        for i in range(1, 7)
    ]
    trace = tmp_path / "llm_script.json"
    script = write_script_episodes(
        FakeLLM([dict(_VALID_PAYLOAD, segments=segments)]),
        _EPISODES,
        project_name="测试剧",
        angle_block="",
        trace_path=trace,
        min_segments=2,
    )
    assert [segment.highlight for segment in script.segments] == [True] * 4 + [False] * 2
    assert script.highlights_clamped == 2
    attempt = json.loads(trace.read_text(encoding="utf-8"))["attempts"][-1]
    assert attempt["highlights_clamped"] == 2
