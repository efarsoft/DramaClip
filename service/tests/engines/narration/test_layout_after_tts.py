"""先出语音、再选画面（2026-10-06 业主裁决）：TTS 实测时长到手后整体重铺时间轴。

超短与交叉的编排期窗口只是占位（超短三拍互相重叠、交叉桥段叠在下个场景开头），
实测一到手按模式规则重铺：超短从候选池挑放得下的冲突窗、三拍精确落位；交叉
桥段放进场景间空隙、场景原声窗原样。布局 guessing（预算/前伸/收口）降级为兜底。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import pipeline
from dramaclip.engines.narration import synthesis as synthesis
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    SceneCandidate,
    TimelineSegment,
)
from tests.tts_stub import StubTts


def _voice_slots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    plan: PlanData,
    durations: dict[str, float],
    source_durations: dict[str, float],
    **kwargs: Any,
) -> PlanData:
    """按槽位给实测时长并跑完整合成+布局。探针键 = 内容寻址文件名首段（槽位前缀）。"""

    def probe(path: Path) -> float:
        return durations[str(Path(path).stem.split("-")[0])]

    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: StubTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", probe)
    return pipeline.synthesize_narration_texts(
        plan,
        {"tts.engine": "edge"},
        tmp_path,
        source_durations=source_durations,
        **kwargs,
    )


def _ultra_plan(pool: list[SceneCandidate]) -> PlanData:
    """旧编排形状的超短方案：三拍占位窗互相重叠（布局前的真实形状）。"""
    return PlanData(
        mode="ultra_short_hook",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=68.13, end=68.13,
                audio="narration", narration_id="hook-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=68.13, end=72.66, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=72.66, end=76.66,
                audio="narration", narration_id="cta-1",  # type: ignore[arg-type]
            ),
        ],
        narration_texts=[
            NarrationText(id="hook-1", text="钩子文案"),
            NarrationText(id="cta-1", text="点击左下角，免费观看全集。"),
        ],
        scene_pool=pool,
    )


# ---- 超短：候选池按实测时长选景 ----------------------------------------------


def test_ultra_layout_picks_the_first_candidate_that_fits_measured_durations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """钩子实测 20s：第一个候选集尾放不下 CTA，自动落到第二个；三拍精确落位。"""
    plan = _ultra_plan(
        [
            SceneCandidate(episode_id="ep1", start=60.0, end=64.5),  # 64.5+8=72.5 > 70
            SceneCandidate(episode_id="ep1", start=40.0, end=44.5),  # 前 40≥20 ✓ 尾 52.5≤70 ✓
        ]
    )
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"hook": 20.0, "cta": 8.0}, {"ep1": 70.0}
    )
    assert [(s.start, s.end, s.audio, s.narration_id) for s in result.timeline] == [
        (20.0, 40.0, "narration", "hook-1"),
        (40.0, 44.5, "original", None),
        (44.5, 52.5, "narration", "cta-1"),
    ]


def test_ultra_unfit_cta_without_rewriter_raises_actionable_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """核心槽放不下且没有收短出口：给可行动终态错误（实测/可用/配置模型），不静默出残片。"""
    plan = _ultra_plan([SceneCandidate(episode_id="ep1", start=60.0, end=64.5)])
    with pytest.raises(RuntimeError) as excinfo:
        _voice_slots(
            monkeypatch, tmp_path, plan, {"hook": 20.0, "cta": 8.0}, {"ep1": 70.0}
        )
    message = str(excinfo.value)
    assert "结尾引导实测 8.0s" in message
    assert "5.5s" in message  # 集尾可用余量 70-64.5
    assert "文案模型" in message


def test_ultra_overlong_hook_is_rewritten_and_relayout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """钩子 67s 远超窗前 30s：进收短循环，重配到 10s 后第二轮按三拍落位并同步文案。"""
    plan = _ultra_plan([SceneCandidate(episode_id="ep1", start=30.0, end=34.5)])
    seen: dict[str, float] = {}

    def probe(path: Path) -> float:
        stem = Path(path).stem
        if stem in seen:
            return seen[stem]
        if stem.startswith("hook"):
            # 第一个内容文件是原始长稿；收短稿内容不同=新 stem，给短时长。
            seen[stem] = 67.0 if not any(k.startswith("hook") for k in seen) else 10.0
        else:
            seen[stem] = 3.0
        return seen[stem]

    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: StubTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", probe)

    calls: list[tuple[str, int]] = []

    def rewrite(text: str, target_chars: int) -> str:
        calls.append((text, target_chars))
        return "短钩子"

    result = pipeline.synthesize_narration_texts(
        plan,
        {"tts.engine": "edge"},
        tmp_path,
        source_durations={"ep1": 70.0},
        rewrite_for_fit=rewrite,
    )
    assert calls and calls[0][0] == "钩子文案"
    assert calls[0][1] == 8  # 4 字 / 67s 的极低语速下仍守 8 字下限
    assert [(s.start, s.end, s.audio, s.narration_id) for s in result.timeline] == [
        (20.0, 30.0, "narration", "hook-1"),
        (30.0, 34.5, "original", None),
        (34.5, 37.5, "narration", "cta-1"),
    ]
    assert result.narration_texts[0].text == "短钩子"


def test_ultra_without_pool_falls_back_to_the_patch_ladder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """旧方案没有候选池：走游标修补兜底（前伸/收口），行为与重构前一致。"""
    plan = _ultra_plan([])
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"hook": 6.0, "cta": 3.0}, {"ep1": 77.07}
    )
    assert [(s.start, s.end, s.audio) for s in result.timeline] == [
        (62.13, 68.13, "narration"),  # 钩子实测 6s：起点前伸，尾锚 68.13
        (68.13, 72.66, "original"),
        (72.66, 75.66, "narration"),
    ]


# ---- 交叉：桥段落进场景间空隙 -------------------------------------------------


def _cross_plan() -> PlanData:
    return PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=40.0, end=44.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=40.0, end=47.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=60.0, end=64.0,
                audio="narration", narration_id="cross-2",  # type: ignore[arg-type]
            ),
        ],
        narration_texts=[
            NarrationText(id="cross-1", text="承接上一幕"),
            NarrationText(id="cross-2", text="留个缺口"),
        ],
    )


def test_cross_bridges_land_in_the_gaps_between_scenes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """桥段收尾锚在下个场景开头、向前伸进空隙；末段桥接在自己场景窗之后。

    旧布局桥段叠在下个场景开头，IndexTTS 实测一超长就把场景顶出集尾
    （真机 2026-10-06：cross-3 差 0.16s 整条判死）。"""
    plan = _cross_plan()
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"cross": 6.0}, {"ep1": 90.0}
    )
    assert [(s.start, s.end, s.audio) for s in result.timeline] == [
        (10.0, 18.0, "original"),
        (34.0, 40.0, "narration"),  # 桥1：锚在下个场景 40s 开头，前伸 6s 进空隙
        (40.0, 47.0, "original"),
        (47.0, 53.0, "narration"),  # 末段桥：接在本场景窗后，时长=实测
    ]


def test_cross_bridge_that_does_not_fit_the_gap_is_dropped_with_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """空隙放不下桥段实测时长：弃段留痕、成片继续（业主裁决 2026-10-26
    「素材时长不够或太长应重新选取判断，而不是失败」），不裁音、不重播。"""
    import logging

    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=22.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    with caplog.at_level(logging.WARNING, logger="dramaclip.engines.narration.synthesis"):
        result = _voice_slots(monkeypatch, tmp_path, plan, {"cross": 6.0}, {"ep1": 90.0})
    assert [(s.start, s.end, s.audio) for s in result.timeline] == [
        (10.0, 18.0, "original"),
        (20.0, 26.0, "original"),
    ]
    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert "cross-1" in joined and "弃用" in joined


def test_cross_bridge_start_snaps_to_nearest_scene_cut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """结构层音画同步：实测重排后的段起点吸附回 ±0.5s 内最近的视觉切点——
    剪口落在换镜头处，旁白不从镜头中段起播。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=22.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=40.0, end=47.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    result = _voice_slots(
        monkeypatch,
        tmp_path,
        plan,
        {"cross": 6.0},
        {"ep1": 90.0},
        scene_cuts={"ep1": [33.7, 40.0]},
    )
    bridge = next(s for s in result.timeline if s.audio == "narration")
    # 右对齐落位在 34.0，吸附到 0.3s 外的切点 33.7（33.7+6=39.7 仍在空隙内）
    assert (bridge.start, bridge.end) == (33.7, 39.7)


def test_cross_bridge_snap_rejected_when_it_breaks_the_gap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """吸附会把段尾顶出空隙右沿时放弃吸附：吸附是增强不是义务。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=22.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=40.0, end=47.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    result = _voice_slots(
        monkeypatch,
        tmp_path,
        plan,
        {"cross": 6.0},
        {"ep1": 90.0},
        scene_cuts={"ep1": [34.4]},  # 吸附后 34.4+6=40.4 > 40 破坏空隙右沿 → 原值
    )
    bridge = next(s for s in result.timeline if s.audio == "narration")
    assert (bridge.start, bridge.end) == (34.0, 40.0)


def test_cross_bridge_too_long_for_its_gap_moves_to_a_later_bigger_gap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """桥段实测超首选空隙：依次尝试同集后续更大空隙（业主裁决「重新选取」），
    改锚后仍 re-stamp 成锚点集号。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=18.0, end=22.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep1", start=20.0, end=26.0, audio="original"),
            TimelineSegment(episode_id="ep1", start=60.0, end=70.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    result = _voice_slots(monkeypatch, tmp_path, plan, {"cross": 12.0}, {"ep1": 90.0})
    assert [(s.start, s.end, s.audio) for s in result.timeline] == [
        (10.0, 18.0, "original"),
        (20.0, 26.0, "original"),
        (48.0, 60.0, "narration"),  # 首选空隙只有 2s，改锚到 60s 场景前的 34s 空隙
        (60.0, 70.0, "original"),
    ]


def test_cross_bridge_into_another_episode_needs_no_gap_partner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """跨集桥：锚点在 ep2 的场景开头，空隙只看 ep2 自己（集内 0 起算）。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep2", start=10.0, end=14.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep2", start=10.0, end=16.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    result = _voice_slots(monkeypatch, tmp_path, plan, {"cross": 6.0}, {"ep1": 90.0, "ep2": 40.0})
    assert [(s.episode_id, s.start, s.end, s.audio) for s in result.timeline] == [
        ("ep1", 10.0, 18.0, "original"),
        ("ep2", 4.0, 10.0, "narration"),
        ("ep2", 10.0, 16.0, "original"),
    ]


# ---- 模型兼容 ----------------------------------------------------------------


def test_plan_data_without_scene_pool_validates_empty() -> None:
    """旧库行没有 scene_pool 键：默认空表，布局自动退回游标修补。"""
    raw = PlanData(mode="full_narration").model_dump()
    raw.pop("scene_pool")
    assert PlanData.model_validate(raw).scene_pool == []


def test_cross_layout_restamps_bridge_to_anchor_episode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """跨集桥的编排层集号（build_cross 盖当前场景集）与布局锚点集号（下一场景集）
    不同：落位必须改章到锚点集——保留旧集号会让 start=下一集时钟−时长 落进本集
    的错误位置（本集场景起点普遍 ≈0，直接负起点误报判死），encoder 还会按旧集号
    从错集取画面。布局测试此前只有手工 ep2 桥的用例，没盖住真实产物形状。"""
    plan = PlanData(
        mode="cross_narration",
        timeline=[
            TimelineSegment(episode_id="ep1", start=10.0, end=18.0, audio="original"),
            TimelineSegment(
                episode_id="ep1", start=15.0, end=19.0,
                audio="narration", narration_id="cross-1",  # type: ignore[arg-type]
            ),
            TimelineSegment(episode_id="ep2", start=10.0, end=16.0, audio="original"),
        ],
        narration_texts=[NarrationText(id="cross-1", text="承接上一幕")],
    )
    result = _voice_slots(
        monkeypatch, tmp_path, plan, {"cross": 4.0}, {"ep1": 90.0, "ep2": 40.0}
    )
    assert [(s.episode_id, s.start, s.end, s.audio) for s in result.timeline] == [
        ("ep1", 10.0, 18.0, "original"),
        ("ep2", 6.0, 10.0, "narration"),
        ("ep2", 10.0, 16.0, "original"),
    ], "桥段落进 ep2 空隙后必须改章 ep2，时间戳与集号同轴"
