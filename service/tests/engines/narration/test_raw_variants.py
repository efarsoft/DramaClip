"""纯原片出片模板卡形态变体（M1b）：能力判定 / 跨集选区 / 金句回链 / 默认零变化。

钉住四件事：
- 模板卡 params / promo_tasks 到能力的映射（BGM/字幕/flavor），默认 raw_clip 三样全空；
- 跨集高光混剪选窗守住「≥2 集、单集 ≤60%」，并交由 L1 软缺陷兜底；
- 金句卡每段标签齐全、金句逐字出自该段台词（不编造），缺了落软缺陷；
- climax 预设走大字幕 whole_line，不写系统字体族名（随包字体是唯一真相）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from dramaclip.api.subtitle_prepare import SubtitlePreparer
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import mode_templates, raw_variants
from dramaclip.engines.narration.casting import EpisodeMaterial, EpisodeScene, stamp
from dramaclip.engines.narration.models import (
    PlanData,
    RawClipOptions,
    StoryBeat,
    Storyline,
    StrategySpec,
    TimelineSegment,
)
from dramaclip.engines.narration.modes import build_raw_clip
from dramaclip.engines.semantic.models import ConflictScore
from dramaclip.engines.subtitle import presets as subtitle_presets
from dramaclip.engines.subtitle.ass_generator import Canvas, build_ass, line_char_cap

_SYSTEM_FAMILIES = (
    "Microsoft YaHei",
    "SimHei",
    "SimSun",
    "PingFang",
    "微软雅黑",
    "宋体",
    "黑体",
)


def _scene(
    number: int, episode_id: str, index: int, start: float, end: float, score: int
) -> EpisodeScene:
    return EpisodeScene(
        number=number,
        episode_id=episode_id,
        scene_index=index,
        start=start,
        end=end,
        score=score,
    )


def _line_fixture() -> tuple[list[EpisodeScene], dict[str, EpisodeMaterial], Storyline]:
    ep1 = [
        ConflictScore(scene_index=0, start=0, end=6, score=80),
        ConflictScore(scene_index=1, start=10, end=16, score=65),
    ]
    ep2 = [
        ConflictScore(scene_index=0, start=0, end=6, score=70),
        ConflictScore(scene_index=1, start=10, end=16, score=96),
    ]
    material = {
        "ep1": EpisodeMaterial(
            number=1,
            asr=[
                AsrSegment(start=0.5, end=5.5, text="她把药方藏进袖口，谁也没看见", speaker="女主"),
                AsrSegment(start=10.5, end=15.5, text="族长当众拦人，不准她进祠堂", speaker="族长"),
            ],
        ),
        "ep2": EpisodeMaterial(
            number=2,
            asr=[
                AsrSegment(start=0.5, end=5.5, text="沈修远被关进柴房", speaker="管家"),
                AsrSegment(start=10.5, end=15.5, text="这份药方是假的，你被调包了", speaker="女主"),
            ],
        ),
    }
    storyline = Storyline(
        beats=[
            StoryBeat(episode=1, quote="她把药方藏进袖口"),
            StoryBeat(episode=1, quote="族长当众拦人，不准她进祠堂"),
        ],
        climax=StoryBeat(episode=2, quote="这份药方是假的，你被调包了"),
        ending=StoryBeat(episode=2, quote="这份药方是假的，你被调包了"),
    )
    return stamp([(1, "ep1", ep1), (2, "ep2", ep2)]), material, storyline


# ---------------------------------------------------------------- 能力判定


def test_truthy_and_template_capabilities() -> None:
    assert raw_variants.truthy(True) and raw_variants.truthy("TRUE")
    assert raw_variants.truthy("1") and raw_variants.truthy("on")
    assert not raw_variants.truthy("0") and not raw_variants.truthy("")
    assert not raw_variants.truthy(None)

    assert raw_variants.allows_bgm({"export.bgm": "1"})
    assert not raw_variants.allows_bgm({})
    assert raw_variants.allows_subtitle({"subtitle.burn": "true"})
    assert raw_variants.allows_subtitle({"subtitle.default_preset": "climax"})
    assert not raw_variants.allows_subtitle({})

    assert raw_variants.flavor_of({"subtitle.default_preset": "climax"}, ()) == "quote_card"
    assert raw_variants.flavor_of({}, ("retain",)) == "highlight_mix"
    assert raw_variants.flavor_of({"export.bgm": "1"}, ()) == "highlight_mix"
    assert raw_variants.flavor_of({}, ()) is None


def test_builtin_raw_template_cards_declare_their_capabilities() -> None:
    mix = mode_templates.resolve("t_a0000002", {})
    assert mix.base == "raw_clip" and mix.promo_tasks == ("retain",)
    assert raw_variants.allows_bgm(mix.params)
    assert raw_variants.allows_subtitle(mix.params)
    assert raw_variants.flavor_of(mix.params, mix.promo_tasks) == "highlight_mix"

    quote = mode_templates.resolve("t_a0000003", {})
    assert quote.base == "raw_clip" and quote.promo_tasks == ("retain",)
    assert raw_variants.allows_subtitle(quote.params)
    assert not raw_variants.allows_bgm(quote.params)
    assert quote.params["subtitle.default_preset"] == "climax"
    assert raw_variants.flavor_of(quote.params, quote.promo_tasks) == "quote_card"

    dense = mode_templates.resolve("t_a0000001", {})
    assert raw_variants.flavor_of(dense.params, dense.promo_tasks) is None

    plain = mode_templates.resolve("raw_clip", {})
    assert plain.params == {} and plain.promo_tasks == ()
    assert not raw_variants.allows_bgm(plain.params)
    assert not raw_variants.allows_subtitle(plain.params)
    assert raw_variants.flavor_of(plain.params, plain.promo_tasks) is None


# ---------------------------------------------------------------- 跨集选区


def test_select_cross_episode_windows_adds_another_episode() -> None:
    windows = [
        _scene(1, "ep1", 0, 0, 10, 95),
        _scene(1, "ep1", 1, 10, 20, 90),
        _scene(1, "ep1", 2, 20, 30, 85),
        _scene(2, "ep2", 0, 0, 8, 80),
    ]
    selected = raw_variants.select_cross_episode_windows(windows, 20)
    assert len({scene.episode_id for scene in selected}) >= 2, "跨集高光混剪不能只留一集"
    scores = [scene.score for scene in selected]
    assert scores == sorted(scores, reverse=True), "输出按冲突分降序"


def test_select_cross_episode_windows_trims_dominant_episode() -> None:
    windows = [
        _scene(1, "ep1", 0, 0, 10, 90),
        _scene(1, "ep1", 1, 10, 20, 80),
        _scene(1, "ep1", 2, 20, 30, 70),
        _scene(2, "ep2", 0, 0, 5, 60),
        _scene(2, "ep2", 1, 5, 10, 50),
    ]
    selected = raw_variants.select_cross_episode_windows(windows, None)
    durations: dict[str, float] = {}
    for scene in selected:
        durations[scene.episode_id] = durations.get(scene.episode_id, 0.0) + (
            scene.end - scene.start
        )
    total = sum(durations.values())
    assert total > 0 and len(durations) == 2
    assert max(durations.values()) / total <= 0.60 + 1e-9, durations


def test_select_cross_episode_windows_dedupes_same_window() -> None:
    scene = _scene(1, "ep1", 0, 0, 8, 80)
    selected = raw_variants.select_cross_episode_windows([scene, scene], None)
    assert len(selected) == 1


# ---------------------------------------------------------------- 标注与金句


def test_annotate_segments_fills_labels_and_quote_card_subtitle() -> None:
    _scenes, material, _storyline = _line_fixture()
    plan = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep2", start=10.5, end=15.5, audio="original")],
    )
    assert raw_variants.annotate_segments(plan, material, None) is plan

    mix = raw_variants.annotate_segments(plan, material, "highlight_mix")
    seg = mix.timeline[0]
    assert seg.speaker_label == "女主"
    assert seg.emotion_label
    assert seg.subtitle_text is None, "高光混剪不写金句字幕"

    quote = raw_variants.annotate_segments(plan, material, "quote_card")
    qseg = quote.timeline[0]
    assert qseg.subtitle_text == "这份药方是假的，你被调包了"
    assert qseg.speaker_label == "女主"
    assert qseg.emotion_label


def test_quote_card_defects_flag_ungrounded_and_missing_labels() -> None:
    material = {
        "ep1": EpisodeMaterial(
            number=1, asr=[AsrSegment(start=0, end=4, text="真实台词，你骗我")]
        )
    }
    good = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0, end=4, subtitle_text="真实台词，你骗我",
                speaker_label="女主", emotion_label="anger",
            )
        ],
    )
    assert raw_variants.quote_card_defects(good, material) == []

    bad = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0, end=4, subtitle_text="编造的台词",
                speaker_label="女主", emotion_label="anger",
            )
        ],
    )
    rows = raw_variants.quote_card_defects(bad, material)
    assert [row["rule_id"] for row in rows] == ["RAW_QUOTE_NOT_GROUNDED"]
    assert all(row["severity"] == "soft" for row in rows)

    unlabeled = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0, end=4, subtitle_text="真实台词，你骗我"
            )
        ],
    )
    rows = raw_variants.quote_card_defects(unlabeled, material)
    assert [row["rule_id"] for row in rows] == ["RAW_QUOTE_LABEL_MISSING"]


def test_cross_episode_defects_flag_single_and_dominant() -> None:
    single = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0, end=6, audio="original"),
            TimelineSegment(episode_id="ep1", start=10, end=16, audio="original"),
        ],
    )
    rows = raw_variants.cross_episode_defects(single)
    assert [row["rule_id"] for row in rows] == ["RAW_HIGHLIGHT_SINGLE_EPISODE"]

    dominant = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0, end=9, audio="original"),
            TimelineSegment(episode_id="ep2", start=0, end=1, audio="original"),
        ],
    )
    rows = raw_variants.cross_episode_defects(dominant)
    assert [row["rule_id"] for row in rows] == ["RAW_HIGHLIGHT_EPISODE_DOMINANT"]

    balanced = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(episode_id="ep1", start=0, end=5, audio="original"),
            TimelineSegment(episode_id="ep2", start=0, end=5, audio="original"),
        ],
    )
    assert raw_variants.cross_episode_defects(balanced) == []


def test_finish_variant_is_noop_without_flavor_and_appends_soft_defects() -> None:
    plain = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0, end=4, audio="original")],
        strategy=StrategySpec(raw=RawClipOptions()),
    )
    assert raw_variants.finish_variant(plain, None, plain.strategy) is plain

    material = {
        "ep1": EpisodeMaterial(
            number=1, asr=[AsrSegment(start=10, end=14, text="真实台词，你骗我")]
        )
    }
    quote = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0, end=4, audio="original",
                subtitle_text="编造的台词", speaker_label="女主", emotion_label="anger",
            )
        ],
        strategy=StrategySpec(raw=RawClipOptions(variant_flavor="quote_card")),
    )
    finished = raw_variants.finish_variant(quote, material, quote.strategy)
    assert [row["rule_id"] for row in finished.defects] == ["RAW_QUOTE_NOT_GROUNDED"]


# ---------------------------------------------------------------- 编排接线


def test_default_raw_clip_build_stays_unannotated() -> None:
    scenes, material, storyline = _line_fixture()
    plan = build_raw_clip(
        scenes,
        [],
        StrategySpec(raw=RawClipOptions(avoid_history=False)),
        material,
        storyline=storyline,
        promo_task="retain",
    )
    assert plan.timeline
    assert all(seg.speaker_label is None for seg in plan.timeline)
    assert all(seg.emotion_label is None for seg in plan.timeline)
    assert all(seg.subtitle_text is None for seg in plan.timeline)
    assert plan.defects == []


def test_highlight_mix_build_annotates_and_crosses_episodes() -> None:
    scenes, material, storyline = _line_fixture()
    strategy = StrategySpec(
        raw=RawClipOptions(avoid_history=False, variant_flavor="highlight_mix")
    )
    plan = build_raw_clip(
        scenes, [], strategy, material, storyline=storyline, promo_task="retain"
    )
    assert plan.timeline
    assert len({seg.episode_id for seg in plan.timeline}) >= 2
    assert all(seg.speaker_label and seg.emotion_label for seg in plan.timeline)
    assert all(seg.subtitle_text is None for seg in plan.timeline)
    assert plan.defects == []


def test_quote_card_build_grounds_each_quote_in_its_window() -> None:
    scenes, material, storyline = _line_fixture()
    strategy = StrategySpec(raw=RawClipOptions(avoid_history=False, variant_flavor="quote_card"))
    plan = build_raw_clip(
        scenes, [], strategy, material, storyline=storyline, promo_task="retain"
    )
    assert plan.timeline
    for seg in plan.timeline:
        assert seg.speaker_label and seg.emotion_label
        assert seg.subtitle_text
        window_texts = {
            str(line.text or "").strip()
            for line in material[seg.episode_id].asr
            if line.end > seg.start and line.start < seg.end
        }
        assert seg.subtitle_text in window_texts, (seg.subtitle_text, window_texts)


# ---------------------------------------------------------------- 预设与金句大字


def test_climax_preset_is_large_whole_line_and_font_neutral() -> None:
    preset = subtitle_presets.get_preset("climax")
    assert preset["preset_id"] == "climax"
    assert preset["dimensions"]["rhythm"]["type"] == "whole_line"
    assert int(preset["font"]["size"]) >= 96
    assert "name" not in preset["font"], "字幕字面由随包字体决定，预设不许写字体族名"
    text = json.dumps(preset, ensure_ascii=False)
    for family in _SYSTEM_FAMILIES:
        assert family not in text, f"预设里出现系统字体：{family}"
    assert line_char_cap(preset, Canvas(1080, 1920)) >= 1

    ass = build_ass(
        [
            {
                "start": 0.0,
                "end": 2.0,
                "text": "你敢再说一遍",
                "speaker_label": "女主",
                "emotion_label": "anger",
            }
        ],
        preset,
        play_res=(1080, 1920),
    )
    assert "女主" in ass and "你敢再说一遍" in ass


def test_subtitle_preparer_card_preset_override_and_quote_card_branch(
    memory_db: Any, tmp_path: Any
) -> None:
    plan = PlanData(
        mode="raw_clip",
        timeline=[
            TimelineSegment(
                episode_id="ep1",
                start=0.0,
                end=4.0,
                audio="original",
                subtitle_text="你敢再说一遍，我就走",
                speaker_label="女主",
                emotion_label="anger",
            )
        ],
    )
    context = SimpleNamespace(
        conn=memory_db,
        settings={"subtitle.default_preset": "conflict-impact"},
        work_dir=tmp_path,
    )
    default = SubtitlePreparer(context, plan, "exp0", (1080, 1920))
    assert default.preset["preset_id"] == "conflict-impact"
    card = SubtitlePreparer(
        context,
        plan,
        "exp1",
        (1080, 1920),
        card_id="t_a0000003",
        variant_flavor="quote_card",
    )
    assert card.preset["preset_id"] == "climax"
    ass_path = card.dialogue_subtitle(0, 0.0, 4.0)
    assert ass_path is not None
    ass = (tmp_path / "export" / "exp1" / "seg_000.ass").read_text(encoding="utf-8")
    assert "女主" in ass and "你敢再说一遍，我就走" in ass
    assert card.burned_lines[0]
    assert card.clock_stats[-1][0] == len(card.burned_lines[0])
