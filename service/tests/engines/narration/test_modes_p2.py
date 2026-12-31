"""engines.narration.modes_p2：双人聊与主角视角编排。"""

from __future__ import annotations

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.casting import EpisodeMaterial, stamp
from dramaclip.engines.narration.models import PlanData, StrategySpec
from dramaclip.engines.narration.modes_p2 import ROLE_A, ROLE_B, build_dual_host, build_monologue
from dramaclip.engines.semantic.models import ConflictScore
from tests.engines.narration.conftest import assert_slots_paired

_STRATEGY = StrategySpec()


def _scenes() -> list[ConflictScore]:
    return [
        ConflictScore(
            scene_index=index, start=index * 10.0, end=index * 10.0 + 9.0, score=score
        )
        for index, score in enumerate([65, 88, 50, 92, 70])
    ]


def _material() -> dict[str, EpisodeMaterial]:
    """每集三句台词，压在场景中段（模拟「最强台词不在镜头开头」）。"""
    asr = [
        AsrSegment(start=2.0, end=5.0, text="你把我当什么人了"),
        AsrSegment(start=12.0, end=16.0, text="这钱我一分不要，人我带走"),
        AsrSegment(start=32.0, end=36.0, text="你今天敢踏出这个门试试"),
    ]
    return {"ep1": EpisodeMaterial(number=1, asr=asr)}


def _assert_no_overlap(plan: PlanData) -> None:
    by_episode: dict[str, list[tuple[float, float]]] = {}
    for segment in plan.timeline:
        by_episode.setdefault(segment.episode_id, []).append((segment.start, segment.end))
    for episode_id, windows in by_episode.items():
        windows.sort()
        for previous, current in zip(windows, windows[1:], strict=False):
            assert current[0] >= previous[1] - 1e-6, (
                f"{episode_id} 段窗口重叠：{previous} 与 {current} 会看到画面往回跳"
            )


def test_dual_host_puts_original_line_before_the_talk() -> None:
    plan = build_dual_host(stamp([(1, "ep1", _scenes())]), _STRATEGY, _material())
    audios = [segment.audio for segment in plan.timeline]
    assert "original" in audios, "双人聊必须先放一句原声做证据，不能全程两个人在干聊"
    assert "ducked" in audios, "旁白段仍要压原声，让对话可听"
    # 每个旁白段前面紧邻的必须是该峰的原始证据段
    assert audios[0] == "original" and audios[1] == "ducked"
    _assert_no_overlap(plan)


def test_dual_host_roles_follow_function_not_scene_index() -> None:
    plan = build_dual_host(stamp([(1, "ep1", _scenes())]), _STRATEGY, _material())
    texts = plan.narration_texts
    assert len(texts) >= 3
    assert texts[0].role == ROLE_A, "开场恒为 A（替观众问）"
    assert texts[-1].role == ROLE_B, "收尾恒为 B（讲剧的人）"
    assert "开场" in texts[0].brief
    assert "收尾" in texts[-1].brief
    assert "回应" in texts[1].brief, "B 必须回应 A 的上一问，不能另起话题"
    assert "一口气" in texts[1].brief, "B 的回应要限制成可口语表达的短句，不能堆剧情年表"
    voices = {text.voice for text in texts if text.role == ROLE_A}
    assert len(voices) == 1, "A 只有一个音色"
    assert len({text.voice for text in texts if text.role == ROLE_B}) == 1, "B 只有一个音色"


def test_dual_host_without_material_degrades_to_talk_only() -> None:
    plan = build_dual_host(stamp([(1, "ep1", _scenes())]), _STRATEGY, None)
    assert all(segment.audio == "ducked" for segment in plan.timeline)
    assert plan.narration_texts, "缺台词表也要出得了方案（降级，不是报错）"
    assert_slots_paired(plan, "dual_host_chat")


def test_dual_host_empty_safe() -> None:
    plan = build_dual_host([], _STRATEGY, None)
    assert plan.timeline == [] and plan.narration_texts == []


def test_monologue_first_person_single_voice() -> None:
    plan = build_monologue(stamp([(1, "ep1", _scenes())]), _STRATEGY, _material())
    assert plan.mode == "inner_monologue"
    voices = {text.voice for text in plan.narration_texts}
    assert len(voices) == 1, "主角视角应为单一音色"
    # 收尾槽 brief 由 story_contract.closing_brief 统一生成（两句制模板在前），
    # 「第一人称」只出现在槽位那句里，所以这里按「含」判，不按「起头」判。
    assert all("第一人称" in t.brief for t in plan.narration_texts), "全程第一人称"
    opening = plan.narration_texts[0].brief
    assert "主角自己的「我」" in opening, "开场必须明确主角用「我」开口"
    assert "「当你…」式代入" not in opening, "旧口径要求把主角称作「你」，会造成视角分裂"
    assert all(segment.audio == "narration" for segment in plan.timeline)
    assert_slots_paired(plan, "inner_monologue")
    _assert_no_overlap(plan)


def test_build_plan_stamps_final_windows_as_dual_capacity_notes() -> None:
    from dramaclip.engines.narration.pipeline import build_plan

    plan = build_plan(
        "dual_host_chat",
        stamp([(1, "ep1", _scenes())]),
        [],
        _material(),
        {"tts.engine": "cosyvoice_cloud"},
        source_durations={"ep1": 100.0},
    )

    notes = [text.pace_note for text in plan.narration_texts]
    assert any(note for note in notes)
    assert all("秒" in note and "字" in note for note in notes if note)


def test_monologue_peak_gets_a_score_aware_brief() -> None:
    plan = build_monologue(stamp([(1, "ep1", _scenes())]), _STRATEGY, _material())
    assert any("高潮" in text.brief for text in plan.narration_texts), (
        "冲突峰（score≥85）要有高潮槽，不能全用过渡段模板"
    )
