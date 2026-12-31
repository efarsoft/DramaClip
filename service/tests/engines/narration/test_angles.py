"""angles.select_angles：K 条卖点互异的取材角度。

降级禁止（规格 §3.3.1）在此的具体形态是「不许凑数」：选题答不出 K 条互异角度时
必须抛，而不是拿重复的、缺字段的、越界集号的凑够 K 条交给下游——那样界面会显示
K 张卡，其中几张是同一部片换了个说法，正是 §4.3 要拦的老虎机。

**每一条拒绝分支都配了变异检查（Step 6）**：上一批实测抓到四条「分支删了测试照绿」
的用例，本文件不接受那种绿灯。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import angle_recovery, angles, promo_task, story_arc
from dramaclip.engines.semantic.llm_client import (
    LlmContextOverflow,
    LlmResponseFormatError,
    LlmUnavailable,
)
from tests.llm_stub import patch_client_for

# 桩角度轮换合法母题：sanitize 的 arc 校验对每条都生效，不是只查第一条
_ARC_IDS = story_arc.ids()

_SETTINGS = {
    "llm.base_url": "http://llm.test/v1",
    "llm.api_key": "sk-test",
    "llm.model": "test-model",
    "_project_name": "透视眼",
    "_genre": "复仇虐渣",
}

_STRICT_SETTINGS = {**_SETTINGS, "narration.evidence_mode": "strict"}
_EPISODES: list[dict[str, Any]] = [
    {
        "number": number,
        "episode_id": f"ep{number}",
        "duration": 60.0,
        "segments": [
            {
                "start": 1.0,
                "end": 4.0,
                "text": f"第 {number} 集台词一：老周把账本拍在桌上，厂长拦他",
            },
            {"start": 5.0, "end": 8.0, "text": f"第 {number} 集台词二：老周要抢回账本"},
        ],
    }
    for number in (1, 2, 3)
]


class FakeLlm:
    """按队列应答 chat_json，记录每次 system/user prompt 供断言。"""

    calls: list[str] = []
    systems: list[str] = []
    budgets: list[int | None] = []
    queue: list[Any] = []

    def __init__(self, _config: Any, timeout_s: float = 60.0) -> None:
        self.timeout_s = timeout_s

    def chat_json(self, system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        FakeLlm.calls.append(user)
        FakeLlm.systems.append(system)
        FakeLlm.budgets.append(_k.get("max_tokens"))
        item = FakeLlm.queue.pop(0) if len(FakeLlm.queue) > 1 else FakeLlm.queue[0]
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture()
def llm(monkeypatch: pytest.MonkeyPatch) -> Any:
    FakeLlm.calls = []
    FakeLlm.systems = []
    FakeLlm.budgets = []
    FakeLlm.queue = []
    patch_client_for(monkeypatch, angles, FakeLlm)
    return FakeLlm


def _angle(index: int, episode: int) -> dict[str, Any]:
    return {
        "name": f"角度{index}",
        "reason": f"第 {episode} 集这条线最狠",
        "hook": f"第 {episode} 集的开场钩子",
        "arc": _ARC_IDS[(index - 1) % len(_ARC_IDS)],
        "episode_numbers": [episode],
        "spine": {
            "protagonist": f"第{episode}集主角老周",
            "goal": f"在第{episode}集把账本抢回来",
            "counterpart": "厂长，扣着账本的对手",
            "transaction": "没有",
            "turn": "没有",
            "cliffhanger": "账本到底在谁手里",
            "cast": ["老周", "厂长"],
            "evidence": [f"第 {episode} 集台词一", f"第 {episode} 集台词二"],
            "relationships": [
                {
                    "source": "老周",
                    "target": "厂长",
                    "relation": "债主与扣账本的厂长",
                    "debt": "厂长扣着老周的账本",
                    "status": "已经撕破脸",
                }
            ],
            "evidence_props": [
                {
                    "prop_id": f"ledger-{episode}",
                    "name": "账本",
                    "owner": "厂长",
                    "target": "老周",
                    "first_seen": f"第 {episode} 集拍桌",
                    "payoff": "未兑现",
                    "status": "被扣",
                }
            ],
        },
    }


def _payload(count: int = 3) -> dict[str, Any]:
    return {"angles": [_angle(i + 1, i + 1) for i in range(count)]}


def _flat_angle(index: int, episode: int) -> dict[str, Any]:
    """模型按扁平 schema 输出：spine 字段平铺在角度上，没有 spine 这一层。"""
    item = _angle(index, episode)
    item.update(item.pop("spine"))
    return item


def test_flat_spine_fields_are_hoisted(llm: Any) -> None:
    """2026-12-08 现场：五层嵌套时 deepseek-flash 每条角度都少写一个 `}`，
    angles 数组提前闭合，任何 k 都解析失败。改成平铺字段后走同一套校验收口。
    """
    llm.queue = [{"angles": [_flat_angle(i + 1, i + 1) for i in range(3)]}]
    briefs = _select()
    assert [brief.name for brief in briefs] == ["角度1", "角度2", "角度3"]
    assert briefs[0].spine is not None
    assert briefs[0].spine.cast == ["老周", "厂长"]
    assert briefs[0].spine.evidence_props[0].name == "账本"
    assert briefs[0].spine.relationships[0].relation == "债主与扣账本的厂长"


def _select(**overrides: Any) -> list[angles.AngleBrief]:
    kwargs: dict[str, Any] = {
        "mode": "full_narration",
        "mode_label": "全片解说",
        "k": 3,
        "episode_inputs": _EPISODES,
        "settings": _SETTINGS,
        "excluded": [],
    }
    kwargs.update(overrides)
    return angles.select_angles(**kwargs)


def test_returns_k_distinct_briefs(llm: Any) -> None:
    llm.queue = [_payload()]
    briefs = _select()
    assert [brief.name for brief in briefs] == ["角度1", "角度2", "角度3"]
    assert [brief.episode_numbers for brief in briefs] == [[1], [2], [3]]
    assert all(brief.reason and brief.hook for brief in briefs)


def test_prompt_carries_mode_k_and_transcript(llm: Any) -> None:
    llm.queue = [_payload()]
    _select()
    prompt = FakeLlm.calls[0]
    assert "透视眼" in prompt and "全片解说" in prompt
    assert "需要 3 条卖点互异的取材角度" in prompt
    assert "第 1 集台词一" in prompt and "第 3 集台词二" in prompt, "跨集转写未进 prompt"
    assert "至少一个" in prompt, "「一条方案可以取多集」这条约束没交代给模型（规格 §1）"


def test_prompt_asks_for_an_episode_set(llm: Any) -> None:
    """规格 §1 的「跨集方案」：每条角度给出**全部**取材集，可以是一个也可以是多个。

    2026-09-12 裁决之后不再有"单集模式"这回事，故 `select_angles` 也没有 `cross_episode`
    这个形参了——留着它就是一个恒为 True 的开关，而开关的注释会作为一句关于代码的假话
    被提交（「其余模式的编排器一条片只吃一集」，裁决之后不成立）。
    """
    llm.queue = [{"angles": [dict(_angle(1, 1), episode_numbers=[1, 3])]}]
    briefs = _select(mode="dialogue_narration", mode_label="剧情解说", k=1)
    assert briefs[0].episode_numbers == [1, 3]
    assert "至少一个" in FakeLlm.calls[0]
    assert "恰好一个集号" not in FakeLlm.calls[0], "单集约束的措辞还留着"


def test_excluded_angles_are_listed_in_the_prompt(llm: Any) -> None:
    llm.queue = [_payload()]
    _select(excluded=["复仇线"])
    assert "已存在、不得重复的角度：复仇线" in FakeLlm.calls[0]


def test_unconfigured_llm_raises_before_prompt(llm: Any) -> None:
    settings = dict(_SETTINGS, **{"llm.model": ""})
    with pytest.raises(LlmUnavailable, match="引擎"):
        _select(settings=settings)
    assert FakeLlm.calls == [], "未配置就该在发请求之前拦住"


def test_no_transcript_raises(llm: Any) -> None:
    empty = [{"number": 1, "episode_id": "ep1", "duration": 60.0, "segments": []}]
    with pytest.raises(ValueError, match="无米下锅"):
        _select(episode_inputs=empty)


def test_no_episodes_raises(llm: Any) -> None:
    with pytest.raises(ValueError, match="没有带转写的已完成集"):
        _select(episode_inputs=[])


def test_k_below_one_raises(llm: Any) -> None:
    with pytest.raises(ValueError, match="k 必须"):
        _select(k=0)


def test_fewer_angles_than_k_raises(llm: Any) -> None:
    """只答出 2 条却要求 3 条：不许拿重复的补齐，也不许悄悄把 K 降成 2。"""
    llm.queue = [_payload(2), {"angles": []}]
    with pytest.raises(ValueError, match="只给出 2 条角度，要求 3 条"):
        _select()
    assert len(FakeLlm.calls) == 2, "应重试一次"


def test_duplicate_names_raise(llm: Any) -> None:
    llm.queue = [{"angles": [_angle(1, 1), _angle(1, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="角度名重复"):
        _select()


def test_excluded_name_reproposed_raises(llm: Any) -> None:
    payload = {"angles": [dict(_angle(1, 1), name="复仇线"), _angle(2, 2), _angle(3, 3)]}
    llm.queue = [payload, {"angles": []}]
    with pytest.raises(ValueError, match="已被排除"):
        _select(excluded=["复仇线"])


def test_empty_field_raises(llm: Any) -> None:
    payload = {"angles": [dict(_angle(1, 1), hook="  "), _angle(2, 2), _angle(3, 3)]}
    llm.queue = [payload, {"angles": []}]
    with pytest.raises(ValueError, match="不得为空"):
        _select()


def test_unknown_episode_number_raises(llm: Any) -> None:
    llm.queue = [{"angles": [_angle(1, 9), _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="取材集不存在"):
        _select()


def test_empty_episode_list_raises(llm: Any) -> None:
    payload = {
        "angles": [dict(_angle(1, 1), episode_numbers=[]), _angle(2, 2), _angle(3, 3)]
    }
    llm.queue = [payload, {"angles": []}]
    with pytest.raises(ValueError, match="没有给出取材集"):
        _select()


def test_oversize_name_is_truncated_not_rejected(llm: Any) -> None:
    """长度只截断：13 字的角度名不该让整批重掷（长度是最便宜的失败）。"""
    payload = {"angles": [dict(_angle(1, 1), name="长" * 13), _angle(2, 2), _angle(3, 3)]}
    llm.queue = [payload]
    briefs = _select()
    assert len(briefs) == 3
    assert len(briefs[0].name) == angles._MAX_NAME_CHARS


def test_oversize_hook_is_truncated_not_rejected(llm: Any) -> None:
    payload = {"angles": [dict(_angle(1, 1), hook="钩" * 41), _angle(2, 2), _angle(3, 3)]}
    llm.queue = [payload]
    briefs = _select()
    assert len(briefs) == 3
    assert len(briefs[0].hook) <= angles._MAX_HOOK_CHARS


def test_oversize_reason_is_truncated_not_rejected(llm: Any) -> None:
    """理由超 60 字曾经整批作废（真机失败原因之一）。业主裁决：语义和层次比字数重要。"""
    payload = {"angles": [dict(_angle(1, 1), reason="理" * 61), _angle(2, 2), _angle(3, 3)]}
    llm.queue = [payload]
    briefs = _select()
    assert len(briefs) == 3
    assert len(briefs[0].reason) <= angles._MAX_REASON_CHARS
    assert briefs[0].reason != ""


def test_missing_angles_array_raises(llm: Any) -> None:
    llm.queue = [{"nope": 1}, {"angles": []}]
    with pytest.raises(ValueError, match="未返回 angles 数组"):
        _select()


def test_arc_chinese_name_is_resolved(llm: Any) -> None:
    """模型只抄中文名（提示词菜单就是「蓄力爆发(underdog)：…」）必须认。

    2026-12-08 全片解说现场：模型写 arc="蓄力爆发"、校验器只认 id，两条角度
    被判「母题不认识」整批作废。
    """
    card = story_arc.card_of(_ARC_IDS[0])
    llm.queue = [
        {
            "angles": [
                dict(_angle(1, 1), arc=card.name),
                _angle(2, 2),
                _angle(3, 3),
            ]
        }
    ]
    briefs = _select()
    assert briefs[0].arc == card.arc_id


def test_arc_name_with_id_suffix_is_resolved(llm: Any) -> None:
    """「蓄力爆发(underdog)」整串抄回来也要归一成 id。"""
    card = story_arc.card_of(_ARC_IDS[0])
    llm.queue = [
        {
            "angles": [
                dict(_angle(1, 1), arc=f"{card.name}({card.arc_id})"),
                _angle(2, 2),
                _angle(3, 3),
            ]
        }
    ]
    briefs = _select()
    assert briefs[0].arc == card.arc_id


def test_unknown_arc_rejects(llm: Any) -> None:
    """母题不认识就整批不合格（重试或抛）：母题是结构骨架，错值进 prompt 比缺字段更毒。"""
    llm.queue = [
        {"angles": [dict(_angle(1, 1), arc="hero_journey"), _angle(2, 2), _angle(3, 3)]},
        {"angles": []},
    ]
    with pytest.raises(ValueError, match="母题不认识"):
        _select()


def test_empty_arc_rejects(llm: Any) -> None:
    llm.queue = [
        {"angles": [dict(_angle(1, 1), arc=""), _angle(2, 2), _angle(3, 3)]},
        {"angles": []},
    ]
    with pytest.raises(ValueError, match="母题不认识"):
        _select()


def test_prompt_carries_a_promo_task_without_duration(llm: Any) -> None:
    """一剧三版只进叙事任务，不进秒数：时长让位故事是产品红线。"""
    llm.queue = [_payload()]
    _select(promo_task="follow_next")
    prompt = FakeLlm.calls[0]
    assert "【本片形态·结尾钩子片】" in prompt
    assert "一条片只讲一个证据或一次身份升级" in prompt
    assert "不锁秒数" in prompt
    assert "60 秒" not in prompt and "3–5 分钟" not in prompt


def test_promo_task_rejects_unknown_id() -> None:
    with pytest.raises(ValueError, match="未知交付形态"):
        promo_task.block("sixty_seconds")


def test_prompt_carries_arc_menu(llm: Any) -> None:
    """十二张母题卡进选题 system prompt：模型才知道 arc 能填什么、各是什么骨架。"""
    llm.queue = [_payload()]
    _select()
    system = FakeLlm.systems[0]
    assert "叙事母题" in system
    for card_id in story_arc.ids():
        card = story_arc.card_of(card_id)
        assert card is not None and card.name in system


def test_briefs_carry_arc_and_prompt_block_injects_card(llm: Any) -> None:
    """角度带母题出站；prompt_block 把母题结构卡注入成稿（两链共用的通道）。"""
    llm.queue = [_payload()]
    briefs = _select()
    assert [brief.arc for brief in briefs] == list(story_arc.ids())[:3]
    block = angles.prompt_block(briefs[0])
    card = story_arc.card_of(briefs[0].arc)
    assert card is not None
    assert f"叙事母题：{card.name}" in block
    assert "开场：" in block and "结尾：" in block, "结构卡的三段骨架没进成稿 prompt"


def test_zero_copy_reel_sanitize_allows_missing_hook_arc(llm: Any) -> None:
    """零文案选线（raw_clip 等）：hook/arc 不做要求——没有旁白槽位，无处落地。"""
    llm.queue = [
        {
            "angles": [
                {"name": "查抄线", "reason": "跨集因果链最完整", "episode_numbers": [1, 2]},
                {"name": "对决线", "reason": "生死擂收束", "episode_numbers": [3]},
            ]
        }
    ]
    briefs = _select(mode="raw_clip", mode_label="纯原片剪辑", k=2, zero_copy=True)
    assert [b.name for b in briefs] == ["查抄线", "对决线"]
    assert all(b.hook == "" and b.arc == "" for b in briefs)


def test_spine_is_required_for_copy_modes(llm: Any) -> None:
    payload = {"angles": [dict(_angle(1, 1)), _angle(2, 2), _angle(3, 3)]}
    payload["angles"][0].pop("spine")
    llm.queue = [payload, {"angles": []}]
    with pytest.raises(ValueError, match="没有 spine"):
        _select()


def test_spine_empty_goal_rejects_angle(llm: Any) -> None:
    """主角全程被逼、没有主动目标的角度，在选题期就拒，不进入写稿。"""
    first = _angle(1, 1)
    first["spine"]["goal"] = "没有"
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="spine.goal"):
        _select()


def test_spine_evidence_must_be_verbatim_transcript(llm: Any) -> None:
    first = _angle(1, 1)
    first["spine"]["evidence"] = ["模型自己编的一句目标", "另一句编造的证据"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="不在转写原文"):
        _select(settings=_STRICT_SETTINGS)


def test_spine_evidence_tolerates_minor_asr_variant_and_rebinds_verbatim(llm: Any) -> None:
    """ASR/模型摘录差一两个字不该吃掉整批角度；回填到转写原句，禁止保留改写证据。"""
    first = _angle(1, 1)
    first["spine"]["evidence"] = [
        "老周把账本拍在桌上，厂长拦住他",
        "第 1 集台词二",
    ]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    briefs = _select()
    assert briefs[0].spine is not None
    assert "老周把账本拍在桌上，厂长拦他" in briefs[0].spine.evidence[0]
    assert "拦住他" not in briefs[0].spine.evidence[0]


def test_evidence_policy_defaults_loose_warn_and_overrides() -> None:
    # 2026-12-23 起默认 loose：相似度 0.72 / 1 句即放行，且不判死对不上的单句。
    default = angles.evidence_policy({})
    assert (default.mode, default.threshold, default.min_quotes, default.enforce) == (
        "loose", 0.72, 1, False
    )
    strict = angles.evidence_policy({"narration.evidence_mode": "strict"})
    assert (strict.mode, strict.threshold, strict.min_quotes, strict.enforce) == (
        "strict", 0.88, 2, True
    )
    loose = angles.evidence_policy({"narration.evidence_mode": "loose"})
    assert loose.threshold == 0.72 and loose.min_quotes == 1 and loose.enforce is False
    warn = angles.evidence_policy({"narration.evidence_mode": "warn"})
    assert warn.threshold == 0.88 and warn.min_quotes == 2 and warn.enforce is False
    custom = angles.evidence_policy(
        {
            "narration.evidence_match_threshold": "0.6",
            "narration.evidence_min_quotes": "3",
        }
    )
    assert custom.threshold == 0.6 and custom.min_quotes == 3
    # 脏档位/越界/无法解析的值一律回退，不让坏设置打挂选题链。
    bad = angles.evidence_policy(
        {
            "narration.evidence_mode": "nope",
            "narration.evidence_match_threshold": "9",
            "narration.evidence_min_quotes": "0",
        }
    )
    assert (bad.mode, bad.threshold, bad.min_quotes) == ("loose", 0.72, 1)
    # 显式留空 = 跟随当前档位默认（loose 0.72 / 1 句）。
    followed = angles.evidence_policy(
        {
            "narration.evidence_mode": "loose",
            "narration.evidence_match_threshold": "",
            "narration.evidence_min_quotes": "",
        }
    )
    assert followed.threshold == 0.72 and followed.min_quotes == 1


def test_normalize_evidence_override_maps_and_validates() -> None:
    assert angles.normalize_evidence_override(None) == {}
    assert angles.normalize_evidence_override(
        {"mode": "warn", "threshold": "0.7", "min_quotes": "1"}
    ) == {
        "narration.evidence_mode": "warn",
        "narration.evidence_match_threshold": "0.7",
        "narration.evidence_min_quotes": "1",
    }
    # 空串 = 清除自定义、回到档位默认。
    assert angles.normalize_evidence_override({"threshold": ""}) == {
        "narration.evidence_match_threshold": ""
    }
    for bad in (
        {"mode": "bogus"},
        {"threshold": 0.2},
        {"threshold": "abc"},
        {"min_quotes": 9},
        {"min_quotes": "x"},
    ):
        with pytest.raises(ValueError):
            angles.normalize_evidence_override(bad)
    with pytest.raises(ValueError):
        angles.normalize_evidence_override("not-a-dict")


def test_plan_data_evidence_warnings_roundtrip_and_legacy_default() -> None:
    """警告随 plan_data JSON 落库/回读；旧库行缺键为空表，且不碰 defects 排除约定。"""
    from dramaclip.engines.narration.models import PlanData

    plan = PlanData(mode="full_narration", evidence_warnings=["1 句引文未核实"])
    dumped = plan.model_dump()
    assert dumped["evidence_warnings"] == ["1 句引文未核实"]
    assert "defects" not in dumped, "defects 仍走独立 defects_json 列，不进 plan_data"

    restored = PlanData.model_validate(dumped)
    assert restored.evidence_warnings == ["1 句引文未核实"]

    legacy = PlanData.model_validate({"mode": "full_narration"})
    assert legacy.evidence_warnings == []


def test_validate_spine_passes_policy_threshold_to_grounding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """loose/自定义阈值必须真正传到逐句接地，而不是只改了策略对象。"""
    from dramaclip.engines.narration.models import StorySpine

    seen: list[float] = []

    def fake_ground(quote: str, transcript: str, threshold: float = 0.88) -> str | None:
        seen.append(threshold)
        return "转写原句"

    monkeypatch.setattr(angles.angle_evidence, "ground_evidence", fake_ground)
    spine = StorySpine(
        protagonist="老周",
        goal="抢回账本",
        counterpart="厂长",
        cliffhanger="账本在谁手里",
        cast=["老周", "厂长"],
        evidence=["第一句", "第二句"],
    )
    policy = angles.EvidencePolicy(mode="loose", threshold=0.72, min_quotes=2)
    warnings = angles._validate_spine(
        spine, "老周和厂长在场", allowed=(), policy=policy
    )
    assert warnings == []
    assert seen == [0.72, 0.72]
    assert spine.evidence == ["转写原句", "转写原句"]


def test_default_loose_tolerates_unmatched_quote_without_killing_angle(llm: Any) -> None:
    """默认 loose：一句引文对不上只移除该句并留提示，不再把整条角度判死。"""
    first = _angle(1, 1)
    first["spine"]["evidence"] = ["第 1 集台词一", "模型演绎的一句转写外台词"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    briefs = _select(settings={**_SETTINGS, "narration.evidence_mode": ""})
    assert len(briefs) == 3, "一句引文对不上不该重掷或失败"
    assert briefs[0].spine is not None
    assert briefs[0].spine.evidence == ["第 1 集台词一"]
    assert any("未能" in w and "核实" in w for w in briefs[0].warnings)
    assert len(FakeLlm.calls) == 1


def test_warn_evidence_mode_keeps_batch_and_attaches_warning(llm: Any) -> None:
    """warn 档：接不上的引文不判死，移除问题句并把警告挂到该条 brief 上。"""
    first = _angle(1, 1)
    first["spine"]["evidence"] = ["第 1 集台词一", "模型编造的一句不存在的目标"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    settings = {**_SETTINGS, "narration.evidence_mode": "warn"}
    briefs = _select(settings=settings)
    assert len(briefs) == 3
    assert briefs[0].spine is not None
    assert briefs[0].spine.evidence == ["第 1 集台词一"]
    assert briefs[0].warnings
    assert "未能在转写中核实" in briefs[0].warnings[0]
    # 其余两条没有证据警告。
    assert briefs[1].warnings == []


@pytest.mark.parametrize("mode", ["loose", "warn"])
def test_non_strict_cast_name_is_kept_with_warning(llm: Any, mode: str) -> None:
    """自动档（loose/warn）：人物称呼对不上转写不再废整条选题，保留名字并打标。

    cast 同时是关系账端点，不能像问题引文那样移除；警告挂到该条 brief 上供人工核对。
    """
    first = _angle(1, 1)
    first["spine"]["cast"] = ["老周", "龙傲天"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    settings = {**_SETTINGS, "narration.evidence_mode": mode}

    briefs = _select(settings=settings)

    assert len(briefs) == 3
    assert briefs[0].spine is not None
    assert briefs[0].spine.cast == ["老周", "龙傲天"]
    assert any("龙傲天" in w and "称呼" in w for w in briefs[0].warnings)
    assert briefs[1].warnings == []


def test_context_overflow_compacts_transcript_and_output_budget(llm: Any) -> None:
    """DeepSeek 上下文超限后不要原样重问：压缩转写并降低输出预算再试一次。"""
    episodes: list[dict[str, Any]] = []
    for number in (1, 2, 3):
        segments = [
            {
                "start": 1.0,
                "end": 4.0,
                "text": f"第 {number} 集台词一：老周把账本拍在桌上，厂长拦他",
            },
            *[
                {
                    "start": 5.0 + i,
                    "end": 6.0 + i,
                    "text": f"第 {number} 集填充台词 {i}：老周和厂长继续争账本",
                }
                for i in range(120)
            ],
            {"start": 200.0, "end": 203.0, "text": f"第 {number} 集台词二：老周要抢回账本"},
        ]
        episodes.append(
            {"number": number, "episode_id": f"ep{number}", "duration": 220.0, "segments": segments}
        )
    llm.queue = [LlmContextOverflow("the prompt is longer than the context length"), _payload()]
    briefs = _select(episode_inputs=episodes)
    assert len(briefs) == 3
    assert len(FakeLlm.calls) == 2
    assert len(FakeLlm.calls[1]) < len(FakeLlm.calls[0])
    assert "受上下文预算限制" in FakeLlm.calls[1]
    assert FakeLlm.budgets == [angles.ANGLE_MAX_TOKENS, 8192]


def test_strict_cast_must_use_transcript_names(llm: Any) -> None:
    """strict 档人物表不许给角色起新名：名字必须在转写里出现（自动档降级见上）。"""
    first = _angle(1, 1)
    first["spine"]["cast"] = ["老周", "龙傲天"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="spine.cast 有名字不在转写里"):
        _select(settings=_STRICT_SETTINGS)


def test_spine_cast_needs_two_people(llm: Any) -> None:
    first = _angle(1, 1)
    first["spine"]["cast"] = ["老周"]
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="spine.cast 至少 2 人"):
        _select()


def test_spine_is_injected_into_prompt_block(llm: Any) -> None:
    llm.queue = [_payload()]
    briefs = _select()
    block = angles.prompt_block(briefs[0])
    assert "故事脊柱" in block
    assert "他要什么：在第1集把账本抢回来" in block
    assert "结尾悬念：账本到底在谁手里" in block
    assert "人物表（统一称呼）：老周、厂长" in block
    assert "关系账" in block and "老周→厂长：债主与扣账本的厂长" in block
    assert "证据道具" in block and "账本（ledger-1）" in block
    assert "状态：被扣" in block


def test_spine_relationship_endpoint_must_be_in_cast(llm: Any) -> None:
    """关系端点不许用人物表外的新称呼：先定 cast，再写关系。"""
    first = _angle(1, 1)
    first["spine"]["relationships"][0]["target"] = "龙傲天"
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="端点不在 cast"):
        _select(settings=_STRICT_SETTINGS)


def test_spine_relationship_needs_a_specific_relation(llm: Any) -> None:
    """只写「认识」不算关系账：关系必须能解释谁压谁、谁欠谁。"""
    first = _angle(1, 1)
    first["spine"]["relationships"][0]["relation"] = "  "
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="缺 relation"):
        _select(settings=_STRICT_SETTINGS)


def test_spine_evidence_prop_without_source_only_notes(llm: Any, caplog: Any) -> None:
    """道具名换了说法、四层归因都对不上：照常出片，只留一条提示。

    真机失败原文「证据道具「手机」不在转写原文里」直接吃掉一个模式；而手机在短剧里
    几乎必然存在，只是 ASR 写成了「他掏出手机」之外的说法。为它判死整条片，是拿
    最贵的代价换最便宜的收益。
    """
    import logging as _logging

    first = _angle(1, 1)
    first["spine"]["evidence_props"][0].update(
        {"name": "祖传玉佩", "owner": "邻村王掌柜", "first_seen": "开场就给出来了"}
    )
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    with caplog.at_level(_logging.WARNING):
        briefs = _select()
    assert len(briefs) == 3, "没出处不等于这条角度不成立"
    assert briefs[0].spine is not None
    assert briefs[0].spine.evidence_props[0].name == "祖传玉佩"
    assert "找不到出处" in caplog.text
    assert "祖传玉佩" in caplog.text


def test_common_prop_word_is_grounded_without_notes(llm: Any, caplog: Any) -> None:
    """通用实物词（手机）本身就是拍得到的东西，不该被逐字匹配判成编造。"""
    import logging as _logging

    first = _angle(1, 1)
    first["spine"]["evidence_props"][0].update({"name": "手机", "owner": "老周"})
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    with caplog.at_level(_logging.WARNING):
        briefs = _select()
    assert len(briefs) == 3
    assert "找不到出处" not in caplog.text


def test_prop_owner_and_episode_is_enough_attribution(llm: Any, caplog: Any) -> None:
    """第四层归因：主人在剧里出现过 + 首次出现能定位到某一集，就算有出处。"""
    import logging as _logging

    first = _angle(1, 1)
    first["spine"]["evidence_props"][0].update(
        {"name": "那只旧怀表", "owner": "厂长", "first_seen": "第 2 集拍桌时甩出来"}
    )
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    with caplog.at_level(_logging.WARNING):
        briefs = _select()
    assert len(briefs) == 3
    assert "找不到出处" not in caplog.text


def test_spine_evidence_props_need_unique_ids(llm: Any) -> None:
    """同一件道具在同一角度里出现两次，等于关系账没算清。"""
    first = _angle(1, 1)
    first["spine"]["evidence_props"].append(
        dict(first["spine"]["evidence_props"][0], name="账本")
    )
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="prop_id 重复"):
        _select(settings=_STRICT_SETTINGS)


def test_loose_mode_downgrades_asset_issues_to_warning(llm: Any) -> None:
    """默认宽松档：关系/道具账缺项只提示，不因此吃掉整条角度。"""
    first = _angle(1, 1)
    first["spine"]["relationships"] = []
    llm.queue = [{"angles": [first, _angle(2, 2), _angle(3, 3)]}]
    briefs = _select(settings={**_SETTINGS, "narration.evidence_mode": ""})
    assert len(briefs) == 3
    assert any("关系或道具" in w for w in briefs[0].warnings)


def test_prompt_block_skips_unknown_arc(llm: Any) -> None:
    """旧库/桩环境角度没带母题（空串）：prompt_block 优雅跳过，不炸不注入。"""
    brief = angles.AngleBrief(
        name="角度", reason="成立", hook="钩子", arc="", episode_numbers=[1]
    )
    block = angles.prompt_block(brief)
    assert "叙事母题" not in block and "角度" in block


def _with_analysis(episode: dict[str, Any]) -> dict[str, Any]:
    return dict(
        episode,
        conflict_scores=[
            {"start": 60.0, "end": 64.0, "score": 41, "reason": "口角升级"},
            {"start": 100.0, "end": 108.0, "score": 96, "reason": "当众动手"},
        ],
        highlights=[
            {"start": 117.0, "end": 121.0, "score": 76.5, "reason": "生死一线"},
        ],
    )


def test_profiles_rank_by_score_and_carry_reasons() -> None:
    """档案按评分降序、带时间窗与理由：选题模型靠它定位关键拍在哪些集。"""
    block = angles.episode_profiles_block([_with_analysis(dict(_EPISODES[0]))])
    assert "第 1 集" in block and "台词 2 段" in block
    conflict_line = next(line for line in block.splitlines() if "冲突高峰" in line)
    assert conflict_line.index("当众动手") < conflict_line.index("口角升级"), (
        "冲突高峰必须按评分降序（96 分在前），不是按出场顺序"
    )
    assert "100-108s" in block and "生死一线" in block


def test_profiles_absent_when_no_analysis() -> None:
    """没有分析数据的集不占行；全部缺席时整块为空串。"""
    assert angles.episode_profiles_block(list(_EPISODES)) == ""
    assert angles.episode_profiles_block([]) == ""


def test_prompt_carries_episode_profiles(llm: Any) -> None:
    """有分析数据时档案进选题 prompt，且与转写同场；无数据时整块缺席。"""
    llm.queue = [_payload()]
    _select(episode_inputs=[_with_analysis(dict(ep)) for ep in _EPISODES])
    assert "各集档案" in FakeLlm.calls[0]
    assert "当众动手" in FakeLlm.calls[0]
    assert "台词转写" in FakeLlm.calls[0], "档案是转写的补充，不能顶掉转写"

    llm.queue = [_payload()]
    _select()
    assert "各集档案" not in FakeLlm.calls[1], "旧库无分析数据时不放空块占位"


def test_non_object_item_raises(llm: Any) -> None:
    llm.queue = [{"angles": ["一条字符串", _angle(2, 2), _angle(3, 3)]}, {"angles": []}]
    with pytest.raises(ValueError, match="非对象项"):
        _select()


def test_malformed_field_type_raises(llm: Any) -> None:
    payload = {
        "angles": [dict(_angle(1, 1), episode_numbers="第一集"), _angle(2, 2), _angle(3, 3)]
    }
    llm.queue = [payload, {"angles": []}]
    with pytest.raises(ValueError, match="字段不合法"):
        _select()


def test_extra_angles_are_cut_to_k_not_rejected(llm: Any) -> None:
    """多答不是质量问题：K 是用户的旋钮，取前 K 条即可（与「少答」完全不同，少答必抛）。"""
    llm.queue = [_payload(5)]
    assert len(_select()) == 3


def test_gateway_failure_retries_then_raises(llm: Any) -> None:
    llm.queue = [LlmUnavailable("网关 502"), {"angles": []}]
    with pytest.raises(ValueError, match="未产出 3 条合格角度"):
        _select()
    assert len(FakeLlm.calls) == 2


def test_retry_tells_the_model_what_failed(llm: Any) -> None:
    """第二次尝试必须带上一轮的失败原因：模型看不见校验器，同题重问只会重犯
    （实机：两轮都把转写里没有的「寡妇」写进人物表）。"""
    bad = _payload()
    bad["angles"][0]["spine"]["cast"] = ["寡妇", "厂长"]
    llm.queue = [bad, _payload()]
    briefs = _select(settings=_STRICT_SETTINGS)
    assert len(briefs) == 3
    assert len(FakeLlm.calls) == 2
    assert "上一轮输出没通过校验" not in FakeLlm.calls[0]
    assert "上一轮输出没通过校验" in FakeLlm.calls[1]
    assert "寡妇" in FakeLlm.calls[1]
    assert "必须是" in FakeLlm.calls[1]


def test_prompt_block_names_the_selling_point(llm: Any) -> None:
    """成稿 prompt 的角度块：三要素齐备，且措辞由本模块独家持有（两条成稿链共用）。"""
    brief = angles.AngleBrief(
        name="复仇线", reason="第 3 集反杀最狠", hook="他跪着进了门", episode_numbers=[3]
    )
    block = angles.prompt_block(brief)
    assert "复仇线" in block and "第 3 集反杀最狠" in block and "他跪着进了门" in block


def test_same_arc_majority_rejects_batch(llm: Any) -> None:
    """prompt 承诺批内「母题尽量不重复」：K 条全押同一张卡＝伪多样性（母题轮换
    是对单一套路疲劳的解药），整批不合格走重试。"""
    same = [_angle(1, 1), _angle(2, 2), _angle(3, 3)]
    for item in same:
        item["arc"] = _ARC_IDS[0]
    llm.queue.append({"angles": same})
    with pytest.raises(ValueError, match="母题"):
        _select(settings=_STRICT_SETTINGS)


def _payload_with_cast(names: list[str]) -> dict[str, Any]:
    """把三条角度的 cast 与关系端点换成给定名单（转写里不一定有这些词）。"""
    payload = _payload()
    for item in payload["angles"]:
        item["spine"]["cast"] = list(names)
        item["spine"]["relationships"] = [
            {
                "source": names[0],
                "target": names[1],
                "relation": "夫妻",
                "debt": "没有",
                "status": "表面和睦",
            }
        ]
    return payload


def test_cast_from_ocr_hints_passes(llm: Any) -> None:
    """转写只剩「角色A」时，字幕里喊过的称呼（老公/老婆）是合法人物表写法。"""
    llm.queue.append(_payload_with_cast(["老周", "老婆"]))
    briefs = _select(settings={**_SETTINGS, "_cast_hints": "老婆、老公"})

    assert briefs[0].spine is not None
    assert "本剧字幕里出现过的称呼" in llm.calls[0]
    assert "老婆" in llm.calls[0]


def test_cast_hints_do_not_open_the_door_to_invented_names(llm: Any) -> None:
    """strict 档：放行的是字幕里有出处的称呼，不是任意身份代称，寡妇照样被拒。"""
    llm.queue.append(_payload_with_cast(["老周", "寡妇"]))
    with pytest.raises(ValueError, match="不许给角色起新名"):
        _select(settings={**_STRICT_SETTINGS, "_cast_hints": "老婆、老公"})


def test_hint_retry_tells_the_model_where_names_may_come_from(llm: Any) -> None:
    """第二次 prompt 要说清合法称呼的两个来源，别让模型继续猜。"""
    llm.queue.append(_payload_with_cast(["老周", "寡妇"]))
    with pytest.raises(ValueError):
        _select(settings={**_STRICT_SETTINGS, "_cast_hints": "老婆、老公"})

    retry_prompt = llm.calls[1]
    assert "上一轮输出没通过校验" in retry_prompt and "必须是" in retry_prompt


def test_appellation_is_not_an_invented_name(llm: Any) -> None:
    """2026-12-08 现场：剧里喊「妈」，人物表写「岳母」，被判「不许给角色起新名」，
    整个模式零条。岳母是标准亲属称谓，不是编出来的人名，不该被拦。"""
    llm.queue.append(_payload_with_cast(["老周", "岳母"]))
    briefs = _select()

    assert len(briefs) == 3
    assert briefs[0].spine is not None and briefs[0].spine.cast == ["老周", "岳母"]
    assert len(FakeLlm.calls) == 1, "为一句称谓的措辞重掷整批，代价不对等"


def test_possessive_appellation_is_grounded_by_its_owner(llm: Any) -> None:
    """「老周的妈」这种指代本身合法：owner 在转写里出现就是有出处。"""
    llm.queue.append(_payload_with_cast(["老周", "老周的妈"]))
    assert len(_select()) == 3


def test_possessive_appellation_with_unknown_owner_is_rejected(llm: Any) -> None:
    """strict 档 owner 查不到等于凭空造人：龙傲天不存在，他的妈也不存在。"""
    llm.queue.append(_payload_with_cast(["老周", "龙傲天的妈"]))
    with pytest.raises(ValueError, match="不许给角色起新名"):
        _select(settings=_STRICT_SETTINGS)


def test_possessive_single_char_kin_die_is_grounded_by_owner(llm: Any) -> None:
    """口语单字亲属「爹/娘」与「妈/爸」同属合法称谓：「老周的爹」owner 有出处即可。"""
    llm.queue.append(_payload_with_cast(["老周", "老周的爹"]))
    assert len(_select()) == 3


def test_possessive_extended_kin_titles_are_grounded_by_owner(llm: Any) -> None:
    """父系/母系常见单字称谓（叔/舅/姑/奶等）在「X的称谓」结构里同样合法。"""
    llm.queue.append(_payload_with_cast(["老周", "老周的舅"]))
    assert len(_select()) == 3


def test_one_bad_angle_does_not_kill_the_batch(llm: Any) -> None:
    """逐条淘汰：坏的那条只淘汰自己，凑够 K 条就交付、不重掷。"""
    bad = _angle(1, 1)
    bad["spine"]["cast"] = ["老周", "寡妇"]
    llm.queue = [{"angles": [bad, _angle(2, 2), _angle(3, 3)]}]

    briefs = _select(k=2, settings=_STRICT_SETTINGS)

    assert [brief.name for brief in briefs] == ["角度2", "角度3"]
    assert len(FakeLlm.calls) == 1, "够数就该直接交付"


def test_rejected_angle_does_not_burn_its_name(llm: Any) -> None:
    """被淘汰的条目不占名字额度：后面同名但合格的一条仍可入选。"""
    dup = _angle(1, 1)
    dup["spine"]["cast"] = ["老周", "寡妇"]
    llm.queue = [{"angles": [dup, _angle(1, 2), _angle(3, 3)]}]

    briefs = _select(k=2, settings=_STRICT_SETTINGS)

    assert [brief.name for brief in briefs] == ["角度1", "角度3"]


def test_not_enough_good_angles_still_raises_with_reasons(llm: Any) -> None:
    """凑不够照样抛——淘汰不等于放水，且失败原因要带进重试提示。"""
    bad = _angle(1, 1)
    bad["spine"]["cast"] = ["老周", "寡妇"]
    llm.queue = [{"angles": [bad, _angle(2, 2)]}, {"angles": []}]

    with pytest.raises(ValueError, match="只产出 1 条合格角度"):
        _select(k=2, settings=_STRICT_SETTINGS)
    assert "不许给角色起新名" in FakeLlm.calls[1]


def test_format_failure_retries_with_json_correction_without_raw_prose(
    llm: Any, tmp_path: Path
) -> None:
    """模型回散文时下一轮给通用 JSON 纠错指令，不把模型原文当校验说明回喂。"""
    bad = LlmResponseFormatError("LLM 未返回有效 JSON（输出开头：好的，我来给你写三条角度）")
    bad.raw_head = "好的，我来给你写三条角度"
    bad.finish_reason = "stop"
    llm.queue = [bad, _payload()]

    briefs = _select(trace_dir=tmp_path)

    assert len(briefs) == 3
    assert len(FakeLlm.calls) == 2
    retry = FakeLlm.calls[1]
    assert "上一轮输出没通过校验" in retry
    assert "没有返回可解析的 JSON" in retry
    assert "我来给你写三条角度" not in retry
    trace = json.loads(next(tmp_path.glob("llm_angles_*.json")).read_text(encoding="utf-8"))
    first = trace["attempts"][0]
    assert first["error_kind"] == "format"
    assert first["raw_head"] == "好的，我来给你写三条角度"
    assert first["finish_reason"] == "stop"
    assert "没有返回可解析的 JSON" in first["feedback"]
    assert "我来给你写三条角度" not in first["feedback"]


def test_format_failure_terminal_error_is_actionable_without_prose(llm: Any) -> None:
    """连续格式失败时终局错误给出可行动建议，且不携带模型散文正文。"""
    first = LlmResponseFormatError("LLM 未返回有效 JSON（输出开头：好的，我来给你写三条角度）")
    first.raw_head = "好的，我来给你写三条角度"
    last = LlmResponseFormatError("LLM 未返回有效 JSON（输出开头：先说结论，这条线最狠）")
    last.raw_head = "先说结论，这条线最狠"
    llm.queue = [first, last]

    with pytest.raises(ValueError, match="未产出 3 条合格角度") as err:
        _select()

    text = str(err.value)
    assert "更强的文案模型" in text
    assert "诊断日志" in text
    assert "我来给你写" not in text
    assert "先说结论" not in text
    assert len(FakeLlm.calls) == 2


def test_service_failure_retries_same_prompt_without_validation_blame(llm: Any) -> None:
    """网关类失败没拿到模型输出：原样重问，不把服务错误说成输出未通过校验。"""
    llm.queue = [LlmUnavailable("网关 502"), _payload()]

    briefs = _select()

    assert len(briefs) == 3
    assert len(FakeLlm.calls) == 2
    assert FakeLlm.calls[1] == FakeLlm.calls[0]
    assert "上一轮输出没通过校验" not in FakeLlm.calls[1]


def test_validation_error_feedback_is_field_level() -> None:
    """pydantic 字段错误只带字段名与短原因，不把整段输出回喂。"""
    try:
        angles.AngleBrief.model_validate({"name": "x"})
    except ValueError as exc:
        assert angle_recovery.error_kind(exc) == "quality"
        feedback = angle_recovery.feedback_text(exc)
        assert "JSON 字段不符合约定" in feedback
        assert len(feedback) < 400
    else:
        pytest.fail("缺必填字段的 AngleBrief 不应校验通过")
