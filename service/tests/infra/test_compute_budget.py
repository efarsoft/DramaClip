"""算力预算：并行槽位的唯一决策点（核数、内存、显式档三条闸）。"""

from __future__ import annotations

from dramaclip.infra import compute_budget


def _patch_specs(monkeypatch, *, total: float, free: float) -> None:
    from dramaclip.infra import machine

    monkeypatch.setattr(
        machine, "specs", lambda force=False: {"ram_total_gb": total, "ram_free_gb": free}
    )


def test_explicit_setting_wins_and_clamps(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=40.0)
    assert compute_budget.tts_workers("2", "indextts2") == 2
    # 上限 4：再大也只是把同一批核分得更碎
    assert compute_budget.tts_workers("9", "indextts2") == compute_budget._MAX_TTS_WORKERS
    # 非法/负数回到自动档，不抛
    assert compute_budget.tts_workers("abc", "edge") >= 1
    assert compute_budget.tts_workers("-3", "edge") >= 1


def test_small_ram_forces_single_local_worker(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=8.0, free=6.0)
    # 8GB 机器上两个 IndexTTS worker 会直接进换页，收益为负
    assert compute_budget.tts_workers("0", "indextts2") == 1
    # 云端引擎不吃模型内存，小机器照样能并
    assert compute_budget.tts_workers("0", "edge") >= 1


def test_auto_is_bounded_by_free_ram(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=13.0)
    # 13GB 可用 / 6GB 每槽 = 2 槽，哪怕 16 线程能塞下 4 个
    assert compute_budget.tts_workers("0", "indextts2") == 2


def test_auto_never_below_one(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=0.0)
    assert compute_budget.tts_workers("0", "indextts2") >= 1


def test_unknown_engine_counts_as_local(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    # 未配置/auto 的落点不可知，内存按最坏情况（本地克隆系）留余量
    assert compute_budget.is_local_clone_engine("auto")
    assert compute_budget.is_local_clone_engine("")
    assert compute_budget.threads_per_worker("") == compute_budget.threads_per_worker("indextts2")


def test_budget_label_carries_inputs(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=63.9, free=40.0)
    label = compute_budget.budget_label("indextts2", 2)
    assert "tts_slots=2" in label
    assert "ram_total=63.9GB" in label
    assert "engine=indextts2" in label
