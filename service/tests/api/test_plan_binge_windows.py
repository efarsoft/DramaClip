"""长剧情的窗口选择：K 条 = K 个互不重叠的连续集窗口。

纯函数级测试（不碰 DB）：窗口选择的全部分歧都收在 `_binge_windows` 里，
这里直接打它——不用起 service 就能守住「不重叠 / 不缺集 / 按播出序输出」。
"""

from __future__ import annotations

from dramaclip.flows.long_story_inputs import storyline_for_span
from dramaclip.flows.narration import _binge_windows


def test_picks_three_episode_window() -> None:
    profile = {1: (90, True), 2: (80, True), 3: (70, True), 4: (60, True)}
    assert _binge_windows(profile, 1) == [[1, 2, 3]]


def test_windows_never_overlap() -> None:
    profile = {n: (50, True) for n in range(1, 8)}
    chosen = _binge_windows(profile, 3)
    assert chosen == [[1, 2, 3], [4, 5, 6]], "K 条窗口必须互不重叠"


def test_highest_conflict_window_wins() -> None:
    profile = {
        1: (10, True), 2: (20, True), 3: (10, True),
        4: (90, True), 5: (90, True), 6: (90, True),
    }
    assert _binge_windows(profile, 1) == [[4, 5, 6]]


def test_a_single_unusable_episode_kills_the_whole_window() -> None:
    profile = {
        1: (90, True), 2: (80, False), 3: (70, True),
        4: (60, True), 5: (50, True), 6: (40, True),
    }
    chosen = _binge_windows(profile, 2)
    assert [1, 2, 3] not in chosen, "第 2 集不可编排，含它的窗口必须整窗弃用"
    # 跳过第 2 集后从第 3 集起滑：3-5 分更高，6 起就凑不满三集了
    assert chosen == [[3, 4, 5]]


def test_gap_in_episode_numbers_splits_runs() -> None:
    profile = {1: (90, True), 2: (90, True), 5: (90, True), 6: (90, True), 7: (90, True)}
    chosen = _binge_windows(profile, 2)
    assert chosen == [[1, 2], [5, 6, 7]], "断档不能跨档拼窗口；第 1-2 集只有 2 集也降级出方案"
    assert _binge_windows(profile, 1) == [[5, 6, 7]], "先按默认 3 集宽度找满窗"


def test_output_is_in_broadcast_order() -> None:
    profile = {
        1: (10, True), 2: (10, True), 3: (10, True),
        4: (99, True), 5: (99, True), 6: (99, True),
    }
    chosen = _binge_windows(profile, 2)
    assert chosen == [[1, 2, 3], [4, 5, 6]], "输出按起始集号升序，不是得分顺序"


def test_two_episodes_degrade_to_two() -> None:
    assert _binge_windows({1: (90, True), 2: (80, True)}, 1) == [[1, 2]], (
        "连续可用集只有 2 集也要出得了方案"
    )


def test_single_episode_returns_nothing() -> None:
    assert _binge_windows({1: (90, True)}, 1) == [], "连 2 集都凑不出时不硬凑一集"


def test_width_is_configurable_and_clamped() -> None:
    profile = {n: (50, True) for n in range(1, 8)}
    assert _binge_windows(profile, 1, None, 4) == [[1, 2, 3, 4]], "窗口宽度可配 4 集"
    assert _binge_windows(profile, 1, None, 9) == [[1, 2, 3, 4, 5]], "宽度上限 5 集"
    assert _binge_windows(profile, 1, None, 1) == [[1, 2]], "宽度下限 2 集"


def test_window_width_setting_reads_and_clamps() -> None:
    from dramaclip.engines.narration.long_story import window_width

    assert window_width(None) == 3
    assert window_width({}) == 3
    assert window_width({"narration.cost.long_max_episodes": "2"}) == 2
    assert window_width({"narration.cost.long_max_episodes": "5"}) == 5
    assert window_width({"narration.cost.long_max_episodes": "9"}) == 5
    assert window_width({"narration.cost.long_max_episodes": "1"}) == 2
    assert window_width({"narration.cost.long_max_episodes": "abc"}) == 3


def _candidate() -> dict:
    return {
        "name": "药方调包",
        "episodes": [1, 2, 3],
        "beats": [
            {"episode": 1, "quote": "第一拍"},
            {"episode": 2, "quote": "第二拍"},
        ],
        "climax": {"episode": 2, "quote": "第二拍"},
        "ending": {"episode": 3, "quote": "第三拍"},
    }


def test_storyline_for_span_needs_full_window_coverage() -> None:
    candidate = _candidate()
    got = storyline_for_span([candidate], [1, 2, 3])
    assert got is not None
    assert [beat.episode for beat in got.beats] == [1, 2]
    assert got.ending is not None and got.ending.episode == 3
    assert storyline_for_span([candidate], [1, 2, 4]) is None, "窗口集号必须全部有线内拍点"
    assert storyline_for_span([candidate], [1, 2, 3], {"药方调包"}) is None


def test_binge_variants_attach_matching_candidate_storyline(monkeypatch) -> None:
    from dramaclip.flows import narration

    monkeypatch.setattr(
        narration, "_episode_profile", lambda c, e: {1: (50, True), 2: (50, True), 3: (50, True)}
    )
    monkeypatch.setattr(narration, "_episode_suspense", lambda c, e: {})
    monkeypatch.setattr(narration, "_binge_window_hook", lambda c, e, s: "")
    inputs = [{"number": 1}, {"number": 2}, {"number": 3}]
    variants = narration._binge_variants(
        None, "长剧情", inputs, 1, [], None, [_candidate()]
    )
    assert len(variants) == 1
    assert variants[0].storyline is not None
    assert variants[0].storyline.ending is not None
    assert variants[0].storyline.ending.quote == "第三拍"
