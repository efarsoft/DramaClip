"""算力预算：并行槽位的唯一决策点（核数、内存、显式档三条闸）。"""

from __future__ import annotations

from dramaclip.infra import compute_budget


def _patch_specs(monkeypatch, *, total: float, free: float) -> None:
    from dramaclip.infra import machine

    monkeypatch.setattr(
        machine, "specs", lambda force=False: {"ram_total_gb": total, "ram_free_gb": free}
    )


def _patch_cpus(monkeypatch, *, count: int) -> None:
    """把核数钉住：自动档是「核数、内存两道闸取小」，不钉核数时断言随构建机变形。

    GitHub 的 Linux runner 是 4 核 → ``by_cpu = 4 // 4 = 1``，同一条断言在 16 核开发机
    上是 3（2026-12-10 CI 实测）。内存一侧的档位由用例自己的 total/free 决定，核数
    必须同样由用例决定，否则测的就不是函数逻辑而是机器规格。
    """
    monkeypatch.setattr(compute_budget, "cpu_count", lambda: count)


def test_explicit_setting_wins_and_clamps(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=40.0)
    assert compute_budget.tts_workers("2", "audiocpp") == 2
    # 上限 4：再大也只是把同一批核分得更碎
    assert compute_budget.tts_workers("9", "audiocpp") == compute_budget._MAX_TTS_WORKERS
    # 非法/负数回到自动档，不抛
    assert compute_budget.tts_workers("abc", "edge") >= 1
    assert compute_budget.tts_workers("-3", "edge") >= 1


def test_cloud_engine_uses_independent_parallel_setting(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    _patch_cpus(monkeypatch, count=16)
    settings = {
        "hardware.tts_parallel": "1",
        "hardware.cloud_tts_parallel": "0",
    }

    assert compute_budget.resolve_tts_workers(settings, "cosyvoice_cloud") == 4
    assert compute_budget.resolve_tts_workers(settings, "openai_compat") == 4
    assert compute_budget.resolve_tts_workers(settings, "edge") == 4
    # 本地克隆引擎仍只认本地槽位设置，不被云端自动档放大。
    assert compute_budget.resolve_tts_workers(settings, "audiocpp") == 1

    settings["hardware.cloud_tts_parallel"] = "2"
    assert compute_budget.resolve_tts_workers(settings, "cosyvoice_cloud") == 2


def test_auto_tts_engine_stays_on_conservative_local_lane(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    _patch_cpus(monkeypatch, count=16)
    settings = {"hardware.tts_parallel": "1", "hardware.cloud_tts_parallel": "4"}

    # auto 可能回退到 audiocpp；在真正解析出云端引擎前不提前开多槽。
    assert compute_budget.resolve_tts_workers(settings, "auto") == 1


def test_small_ram_forces_single_local_worker(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=8.0, free=6.0)
    # 8GB 机器上两个 IndexTTS worker 会直接进换页，收益为负
    assert compute_budget.tts_workers("0", "audiocpp") == 1
    # 云端引擎不吃模型内存，小机器照样能并
    assert compute_budget.tts_workers("0", "edge") >= 1


def test_auto_is_bounded_by_free_ram(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    _patch_cpus(monkeypatch, count=64)  # 核数一侧放宽，量的就是内存闸
    # 48GB 可用 - 16GB 系统预留 = 32GB，每槽 10.5GB → 3 槽
    assert compute_budget.tts_workers("0", "audiocpp") == 3


def test_auto_is_bounded_by_cpu_count(monkeypatch) -> None:
    """内存给得再足，核数不够也不能多开：4 核 / 每槽 4 线程 = 1 槽。

    2026-12-10 CI（4 核 runner）暴露的形状：上一条在 4 核机器上得 1，与本条同值。
    两条各自只钉一道闸，才能证明两道闸都在生效。
    """
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    _patch_cpus(monkeypatch, count=4)
    assert compute_budget.tts_workers("0", "audiocpp") == 1


def test_auto_reserves_memory_for_other_apps(monkeypatch) -> None:
    """真机事故（2026-12-09）：空闲 25.9GB 被算成 4 槽，4 个 IndexTTS 同时冷启挤爆内存。

    空闲不是可支配：要扣系统预留（≥8GB 且 ≥总量 1/4）再除每槽体积。
    """
    _patch_specs(monkeypatch, total=63.9, free=25.9)
    # 25.9 - 16（1/4 预留）= 9.9GB，放不下一个 10.5GB 的槽 → 1
    assert compute_budget.tts_workers("0", "audiocpp") == 1


def test_per_worker_estimate_covers_the_real_model_size(monkeypatch) -> None:
    """每槽估算必须 ≥ 引擎实测模型体积，否则自动档就是在超卖内存。

    2026-12-09：`_LOCAL_WORKER_RAM_GB` 还写着 6.0，而引擎卡上 IndexTTS-2.5 的模型
    是 10.22GB——常数比模型本身还小，正是「4 个 worker 同时冷启 → 600s 就绪超时」的
    根。这条用例把两者钉在一起：换模型、改常数，任意一边变小都会红。
    """
    assert compute_budget._LOCAL_WORKER_RAM_GB >= 10.22
    assert compute_budget._LOCAL_WORKER_RAM_GB > 6.0


def test_small_free_ram_still_yields_one_slot(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=20.0)
    # 扣掉预留只剩 4GB：连一个槽都放不下，但仍然给 1（不许给 0）
    assert compute_budget.tts_workers("0", "audiocpp") == 1


def test_auto_never_below_one(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=0.0)
    assert compute_budget.tts_workers("0", "audiocpp") >= 1


def test_unknown_engine_counts_as_local(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=64.0, free=48.0)
    # 未配置/auto 的落点不可知，内存按最坏情况（本地克隆系）留余量
    assert compute_budget.is_local_clone_engine("auto")
    assert compute_budget.is_local_clone_engine("")
    assert compute_budget.threads_per_worker("") == compute_budget.threads_per_worker("audiocpp")


def test_budget_label_carries_inputs(monkeypatch) -> None:
    _patch_specs(monkeypatch, total=63.9, free=40.0)
    label = compute_budget.budget_label("audiocpp", 2)
    assert "tts_slots=2" in label
    assert "ram_total=63.9GB" in label
    assert "engine=audiocpp" in label


def test_thread_budgets_scale_with_core_count(monkeypatch) -> None:
    """线程预算跟着核数走：小机器收紧、大机器封顶，不把一台机器开满所有核。"""
    _patch_cpus(monkeypatch, count=4)
    assert compute_budget.llama_threads() == 2
    assert compute_budget.ocr_workers() == 1
    assert compute_budget.analysis_slots() == 1
    assert compute_budget.encode_threads(2) == 2

    _patch_cpus(monkeypatch, count=16)
    assert compute_budget.llama_threads() == 8
    assert compute_budget.ocr_workers() == 4
    assert compute_budget.analysis_slots() == 2
    assert compute_budget.encode_threads(2) == 8

    _patch_cpus(monkeypatch, count=64)
    assert compute_budget.llama_threads() == 8, "上限 8，不随核数无限涨"
    assert compute_budget.ocr_workers() == 4
    assert compute_budget.analysis_slots() == 2
    assert compute_budget.encode_threads(2) == 32
    assert compute_budget.encode_threads(1) == 64


def test_ocr_workers_setting_overrides_clamps_and_falls_back(monkeypatch) -> None:
    _patch_cpus(monkeypatch, count=64)  # 自动档为上限 4
    assert compute_budget.ocr_workers() == 4
    assert compute_budget.ocr_workers(None) == 4
    assert compute_budget.ocr_workers("0") == 4
    assert compute_budget.ocr_workers("2") == 2
    assert compute_budget.ocr_workers("99") == compute_budget._MAX_OCR_WORKERS
    # 脏值/负数回自动，不抛
    assert compute_budget.ocr_workers("abc") == 4
    assert compute_budget.ocr_workers("-3") == 4


def test_analysis_slots_manual_allows_four_but_auto_stays_conservative(monkeypatch) -> None:
    _patch_cpus(monkeypatch, count=4)  # 自动档为 1
    assert compute_budget.analysis_slots("0") == 1
    assert compute_budget.analysis_slots("2") == 2
    # 手动上限 4（多核 + 云端 ASR），但自动档不超过 2
    assert compute_budget.analysis_slots("9") == compute_budget._MAX_ANALYSIS_SLOTS
    assert compute_budget.analysis_slots("bad") == 1
    _patch_cpus(monkeypatch, count=64)
    assert compute_budget.analysis_slots("0") == 2


def test_export_parallel_keeps_historical_two_as_auto() -> None:
    # 自动档必须等于 export_plan 旧的硬编码默认 2，避免升级即改变导出调度。
    assert compute_budget.export_parallel() == 2
    assert compute_budget.export_parallel("0") == 2
    assert compute_budget.export_parallel("1") == 1
    assert compute_budget.export_parallel("4") == 4
    assert compute_budget.export_parallel("8") == compute_budget._MAX_EXPORT_PARALLEL
    assert compute_budget.export_parallel("") == 2
    assert compute_budget.export_parallel("n/a") == 2
