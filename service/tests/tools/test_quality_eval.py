"""B3-13 质量黄金集量化回归：指标算法 + 漂移门禁 + 诚实纪律（算不出=未知不判绿）。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import quality_eval as qe


def _drift_args(**overrides: object) -> dict[str, object]:
    args: dict[str, object] = {
        "cer": 0.02,
        "word_boundary": {"median_s": 0.1, "p95_s": 0.2},
        "selection": {"recall@5": 0.9},
    }
    args.update(overrides)
    return args


# ── 指标一：CER ──
def test_cer_identical_is_zero() -> None:
    assert qe.cer("苏明月", "苏明月") == 0.0


def test_cer_two_chars_both_wrong_is_one() -> None:
    # 传承→穿成：两字全变（替换 2 次）/ 2 字 = 1.0
    assert qe.cer("传承", "穿成") == 1.0


def test_cer_one_of_two_chars_wrong_is_half() -> None:
    # 传承→传成：1 字错 / 2 字 = 0.5
    assert qe.cer("传承", "传成") == 0.5


def test_cer_empty_reference_is_zero() -> None:
    """参考为空：分母 0，约定返回 0.0（无字数可错），不判 NaN。"""
    assert qe.cer("", "任意") == 0.0


def test_cer_empty_hypothesis_counts_full_distance() -> None:
    assert qe.cer("东厂", "") == 1.0


# ── 指标二：词界误差 ──
def test_word_boundary_zero_self_alignment() -> None:
    gold = [(0.0, 2.0), (2.0, 4.0), (4.0, 6.0)]
    out = qe.word_boundary_errors(gold, list(gold))
    assert out is not None
    assert out["median_s"] == 0.0 and out["p95_s"] == 0.0
    assert out["aligned"] == 3 and out["dropped"] == 0


def test_word_boundary_drift_detected() -> None:
    gold = [(0.0, 1.0), (1.0, 2.0), (2.0, 3.0), (3.0, 4.0)]
    pred = [(0.2, 1.2), (1.5, 2.5), (2.0, 3.0), (3.9, 4.9)]
    out = qe.word_boundary_errors(gold, pred)
    assert out is not None
    # start 误差 0.2/0.5/0.0/0.9 → 中位 0.35，P95 取最大附近
    assert out["median_s"] == 0.35
    assert out["max_s"] == 0.9
    assert out["p95_s"] >= 0.5


def test_word_boundary_length_mismatch_reports_dropped() -> None:
    out = qe.word_boundary_errors([(0.0, 1.0), (1.0, 2.0)], [(0.0, 1.0)])
    assert out is not None
    assert out["aligned"] == 1
    assert out["dropped"] == 1


def test_word_boundary_empty_is_unknown() -> None:
    assert qe.word_boundary_errors([], []) is None
    assert qe.word_boundary_errors([(0.0, 1.0)], []) is None


# ── 指标三：选段 recall@k ──
def test_selection_recall_full_hit() -> None:
    gold = [
        {"episode": 1, "start": 0.0, "end": 12.5},
        {"episode": 1, "start": 24.0, "end": 38.0},
    ]
    predicted = [
        {"episode": 1, "start": 0.0, "end": 12.5},  # 命中 gold[0]
        {"episode": 1, "start": 24.0, "end": 38.0},  # 命中 gold[1]
    ]
    out = qe.selection_recall(gold, predicted, k=5)
    assert out is not None
    assert out["recall@5"] == 1.0
    assert out["hits"] == 2


def test_selection_recall_requires_same_episode() -> None:
    """跨集选段不算命中：同时间窗但集号不同 → 0 命中。"""
    gold = [{"episode": 1, "start": 0.0, "end": 12.5}]
    predicted = [{"episode": 2, "start": 0.0, "end": 12.5}]
    out = qe.selection_recall(gold, predicted, k=5)
    assert out is not None
    assert out["hits"] == 0
    assert out["recall@5"] == 0.0


def test_selection_recall_partial_overlap_counts() -> None:
    """重叠 ≥50% 较短窗才算命中：完全不相邻不命中。"""
    gold = [{"episode": 1, "start": 0.0, "end": 10.0}]
    predicted = [
        {"episode": 1, "start": 4.0, "end": 14.0},  # 重叠 6/10 ≥0.5 → 命中
        {"episode": 1, "start": 90.0, "end": 100.0},  # 无重叠 → 不命中
    ]
    out = qe.selection_recall(gold, predicted, k=5)
    assert out is not None
    assert out["hits"] == 1


def test_selection_recall_empty_gold_is_unknown() -> None:
    assert qe.selection_recall([], [{"episode": 1, "start": 0.0, "end": 1.0}]) is None


# ── 漂移门禁：算不出判 unknown，不静默判绿 ──
def test_drift_unknown_metrics_never_green() -> None:
    """缺指标（None）的项判 unknown，整体 all 不得为 pass（诚实纪律）。"""
    out = qe.evaluate_drift({"cer": None, "word_boundary": None, "selection": None})
    assert out["cer"] == "unknown"
    assert out["all"] != "pass"


def test_drift_all_pass_when_in_threshold() -> None:
    metrics = {
        "cer": 0.01,
        "word_boundary": {"median_s": 0.2, "p95_s": 0.5},
        "selection": {"recall@5": 0.8},
    }
    out = qe.evaluate_drift(metrics)
    assert out["all"] == "pass"


def test_drift_cer_over_threshold_fails() -> None:
    out = qe.evaluate_drift(_drift_args(cer=0.09))
    assert out["cer"] == "fail"
    assert out["all"] == "fail"


def test_drift_selection_recall_below_min_fails() -> None:
    out = qe.evaluate_drift(
        {
            "cer": 0.01,
            "word_boundary": {"median_s": 0.1, "p95_s": 0.2},
            "selection": {"recall@5": 0.3},
        }
    )
    assert out["selection_recall"] == "fail"
    assert out["all"] == "fail"


# ── 黄金集装配：缺字段不编造，算不出写 None ──
def test_load_golden_set_missing_files_is_honest(tmp_path: Path) -> None:
    """空目录：reference 空 → compute_metrics 的 cer/word/selection 全 None，不造数。"""
    golden = qe.load_golden_set(tmp_path)
    metrics = qe.compute_metrics(golden)
    assert metrics["cer"] is None
    assert metrics["word_boundary"] is None
    assert metrics["selection"] is None
    drift = qe.evaluate_drift(metrics)
    assert drift["all"] == "unknown"


def test_compute_metrics_self_aligned_golden_set(tmp_path: Path) -> None:
    """自对齐黄金集（word_gold=word_pred）：词界误差恒 0，门禁全绿。"""
    (tmp_path / "transcript.json").write_text(
        '[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月，贱婢配进苏府？"}]',
        encoding="utf-8",
    )
    golden = qe.load_golden_set(tmp_path)
    metrics = qe.compute_metrics(golden)
    assert metrics["word_boundary"] is not None
    assert metrics["word_boundary"]["median_s"] == 0.0
    # 自对齐 cer 也应为 0（参考=假设）
    assert metrics["cer"] == 0.0


# ── CLI 端到端：--check 门禁语义 ──
def test_cli_check_self_aligned_golden_set_passes_with_baseline(tmp_path: Path) -> None:
    """自对齐黄金集全指标在阈内且基线未漂移时，--check 退 0。"""
    (tmp_path / "transcript.json").write_text(
        '[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月，贱婢配进苏府？"}]',
        encoding="utf-8",
    )
    (tmp_path / "script_run.json").write_text(
        '{"output":{"segments":[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月被斥贱婢"}]}}',
        encoding="utf-8",
    )
    golden = qe.load_golden_set(tmp_path)
    baseline = {
        "schema_version": "dramaclip.quality-baseline.v1",
        "fixture_sha256": golden["evidence"].get("fixture_sha256"),
        "metrics": qe.compute_metrics(golden),
    }
    (tmp_path / "quality_baseline_v1.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    assert qe.run_cli(["--fixtures", str(tmp_path), "--check"]) == 0


def test_cli_check_missing_baseline_fails_even_when_metrics_pass(tmp_path: Path) -> None:
    """严格门不能只靠绝对指标通过：基线缺失时必须 fail，样本变化需显式重建基线。"""
    (tmp_path / "transcript.json").write_text(
        '[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月，贱婢配进苏府？"}]',
        encoding="utf-8",
    )
    (tmp_path / "script_run.json").write_text(
        '{"output":{"segments":[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月被斥贱婢"}]}}',
        encoding="utf-8",
    )
    assert qe.run_cli(["--fixtures", str(tmp_path), "--check"]) == 1


def test_cli_check_empty_fixtures_is_unknown_not_green(tmp_path: Path) -> None:
    """缺标注（空目录）：--check 必须退 1；unknown 不是通过，也不能静默放行。"""
    assert qe.run_cli(["--fixtures", str(tmp_path), "--check"]) == 1


def test_cli_report_marks_algorithmic_fixture_not_real_model(
    tmp_path: Path, capsys
) -> None:
    """自对齐黄金集只证明算法实现，输出必须显式声明不是真实模型质量通过。"""
    (tmp_path / "transcript.json").write_text(
        '[{"episode":1,"start":0.0,"end":12.5,"text":"苏明月"}]',
        encoding="utf-8",
    )
    assert qe.run_cli(["--fixtures", str(tmp_path), "--check"]) == 1  # 缺选段真值=unknown
    report = json.loads(capsys.readouterr().out)
    assert report["evidence"]["kind"] == "algorithmic_fixture"
    assert report["evidence"]["self_aligned"] is True
    assert report["evidence"]["real_model"] is False
    assert "不构成真实模型质量通过" in report["evidence"]["note"]


def _write_explicit_pack(root: Path) -> None:
    pack = {
        "schema_version": "dramaclip.quality-golden.v1",
        "samples": [
            {
                "id": "s1",
                "reference": {
                    "text": "苏明月",
                    "words": [
                        {"text": "苏", "start": 0.0, "end": 0.2},
                        {"text": "明", "start": 0.2, "end": 0.4},
                        {"text": "月", "start": 0.4, "end": 0.6},
                    ],
                },
                "prediction": {
                    "text": "苏明日",
                    "words": [
                        {"text": "苏", "start": 0.1, "end": 0.3},
                        {"text": "明", "start": 0.3, "end": 0.5},
                        {"text": "日", "start": 0.5, "end": 0.7},
                    ],
                },
                "selection_gold": [{"episode": "s1", "start": 0.0, "end": 1.0}],
                "selection_pred": [{"episode": "s1", "start": 0.0, "end": 1.0}],
            }
        ],
    }
    (root / "quality_golden_v1.json").write_text(
        json.dumps(pack, ensure_ascii=False), encoding="utf-8"
    )


def test_explicit_pack_is_not_self_aligned(tmp_path: Path) -> None:
    _write_explicit_pack(tmp_path)
    golden = qe.load_golden_set(tmp_path)
    metrics = qe.compute_metrics(golden)
    assert golden["evidence"]["kind"] == "frozen_real_sample"
    assert golden["evidence"]["self_aligned"] is False
    assert metrics["cer"] == 0.3333
    assert metrics["word_boundary"] is not None
    assert metrics["word_boundary"]["median_s"] == 0.1


def test_word_boundary_matching_never_crosses_samples() -> None:
    """两条样本各自错词时，不能把样本 A 的 gold 与样本 B 的 pred 拼起来对齐。"""
    golden = {
        "samples": [{"id": "s1"}, {"id": "s2"}],
        "word_samples": [
            {"gold": [{"text": "甲", "start": 0.0}], "pred": [{"text": "乙", "start": 0.0}]},
            {"gold": [{"text": "乙", "start": 0.0}], "pred": [{"text": "甲", "start": 0.0}]},
        ],
    }
    metrics = qe.compute_metrics(golden)
    assert metrics["word_boundary"] is None


def test_selection_recall_is_per_sample_not_global_top_k() -> None:
    samples = []
    for index in range(2):
        samples.append(
            {
                "id": f"s{index}",
                "reference": {"text": "甲", "words": []},
                "prediction": {"text": "甲", "words": []},
                "selection_gold": [{"episode": f"s{index}", "start": 0.0, "end": 1.0}],
                "selection_pred": [
                    {"episode": f"s{index}", "start": float(n), "end": float(n + 1)}
                    for n in range(4)
                ],
            }
        )
    golden = {"samples": samples}
    metrics = qe.compute_metrics(golden)
    assert metrics["selection"] is not None
    assert metrics["selection"]["recall@5"] == 1.0
    assert metrics["selection"]["sample_recalls"] == [1.0, 1.0]


def test_selection_recall_duplicate_predictions_cannot_exceed_one() -> None:
    gold = [{"episode": "s1", "start": 0.0, "end": 1.0}]
    predicted = [
        {"episode": "s1", "start": 0.0, "end": 1.0},
        {"episode": "s1", "start": 0.1, "end": 1.1},
    ]
    out = qe.selection_recall(gold, predicted, k=5)
    assert out is not None
    assert out["hits"] == 1
    assert out["recall@5"] == 1.0


def test_check_baseline_allows_red_absolute_baseline(tmp_path: Path, capsys) -> None:
    _write_explicit_pack(tmp_path)
    golden = qe.load_golden_set(tmp_path)
    metrics = qe.compute_metrics(golden)
    baseline = {
        "schema_version": "dramaclip.quality-baseline.v1",
        "fixture_sha256": golden["evidence"]["fixture_sha256"],
        "metrics": metrics,
    }
    (tmp_path / "quality_baseline_v1.json").write_text(
        json.dumps(baseline), encoding="utf-8"
    )
    assert qe.evaluate_drift(metrics)["all"] == "fail"
    assert qe.run_cli(["--fixtures", str(tmp_path), "--check-baseline"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["drift"]["all"] == "fail"
    assert report["baseline_drift"]["all"] == "pass"


def test_baseline_drift_is_reported_and_can_fail(tmp_path: Path) -> None:
    _write_explicit_pack(tmp_path)
    baseline = {
        "metrics": {
            "cer": 0.0,
            "word_boundary": {"median_s": 0.0, "p95_s": 0.0},
            "selection": {"recall@5": 1.0},
        }
    }
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(baseline), encoding="utf-8")
    golden = qe.load_golden_set(tmp_path)
    drift = qe.compare_to_baseline(qe.compute_metrics(golden), baseline["metrics"])
    assert drift["cer"]["delta"] == 0.3333
    assert drift["all"] == "fail"
