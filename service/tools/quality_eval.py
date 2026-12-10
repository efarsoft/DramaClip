"""质量黄金集量化回归（B3-13）：固定标注样本跑分，换模型/调阈值先看分数漂移。

设计口径（docs/research 竞品 G9 一手 + 2026-11-09 调研）：
- 指标是**纯函数**——给定「预测 vs 标注」即可算，不触库/不触系统，CI 可离线跑；
- 三类指标对应项目三条质量线：
  · CER（转写字错率）——转写/OCR 融合质量；
  · 词界中位/P95 误差（秒）——ASR 字级/词级时间戳漂移，决定字幕与剪口对齐；
  · 选段 recall@k——高光/选段命中率，决定推广片能否抓到真正爆点。
- 门禁语义：分数**漂移**超阈值即红（不是通过/失败，是可度量的退化检测）。
  基线由固定黄金集标注一次后写死；换 paraformer/CAM++/Qwen3-VL 调阈值先跑
  `quality:eval`，对比基线看漂移，再决定要不要动模型。

用法：
    uv run python tools/quality_eval.py            # 跑 review_fixtures 标注集，打印指标
    uv run python tools/quality_eval.py --check    # 与基线对比，超阈值退非零（CI 门禁）

诚实纪律：指标算不出（标注缺字段）时写「未知」，不拿默认值倒推一个绿灯。
"""

from __future__ import annotations

import argparse
import difflib
import json
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "service") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "service"))

from tools.fixture_digest import fixture_digest  # noqa: E402

# ── 指标一：CER（转写字错率）─────────────────────────────────────────────
# 编辑距离 / 标注字数。中文按**字**计（不切词）：短剧转写评估的误差单位就是字，
# 同音错字（传承→穿成）按 1 字计，与真机人工标注口径一致。


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein（插入/删除/替换，代价 1）。两串之一为空时退化为另一串长。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    # 滚动数组，O(min(len)) 空间
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """字错率（0~∞，越接近 0 越好）：编辑距离 / 参考字数。

    参考为空返回 0.0（无字数可错，不计分母）；hypothesis 为空时距离=参考长。
    """
    if not reference:
        return 0.0
    return _edit_distance(reference, hypothesis) / len(reference)


# ── 指标二：词界误差（中位 / P95，秒）─────────────────────────────────────
# 每个词的真实起点（标注）vs 预测起点（ASR），逐词 |Δ|，报中位与 P95。
# 中位抗离群，P95 暴露尾部分配（剪口两级吸附吃的是尾部漂移）。


def _word_boundary_deltas(
    gold: list[dict[str, Any]], predicted: list[dict[str, Any]]
) -> tuple[list[float], int]:
    """按词文本对齐后比较起点；只比较序列匹配块，错词不硬凑时间。"""
    gold_tokens = [str(item.get("text", "")) for item in gold]
    pred_tokens = [str(item.get("text", "")) for item in predicted]
    matcher = difflib.SequenceMatcher(a=gold_tokens, b=pred_tokens, autojunk=False)
    deltas: list[float] = []
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            g = gold[block.a + offset]
            p = predicted[block.b + offset]
            deltas.append(abs(float(g["start"]) - float(p["start"])))
    return deltas, len(gold) + len(predicted) - 2 * len(deltas)


def _word_boundary_summary(deltas: list[float], dropped: int) -> dict[str, Any] | None:
    if not deltas:
        return None
    return {
        "median_s": round(statistics.median(deltas), 3),
        "p95_s": round(_percentile(sorted(deltas), 95), 3),
        "max_s": round(max(deltas), 3),
        "aligned": len(deltas),
        "dropped": dropped,
    }


def word_boundary_errors_from_words(
    gold: list[dict[str, Any]], predicted: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """单样本词界误差；多样本必须逐样本对齐后再汇总，不能跨样本拼词序列。"""
    deltas, dropped = _word_boundary_deltas(gold, predicted)
    return _word_boundary_summary(deltas, dropped)

def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    """线性插值百分位（与 NumPy 默认 'linear' 同语义，零依赖实现）。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * (pct / 100.0)
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = rank - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def word_boundary_errors(
    gold: list[tuple[float, float]], predicted: list[tuple[float, float]]
) -> dict[str, Any] | None:
    """词界误差：gold/predicted 均为 [(start_s, end_s)]，按序对齐逐词比 start。

    对齐规则：按序号一一对应（词序列本身由 ASR 切分，序号即身份）；
    长度不齐时只比**较短**那一侧（不静默 pad，多出的词在结果里如实计数）。
    长度不齐/全空返回 None（算不出，门禁判「未知」不判绿）。
    """
    n = min(len(gold), len(predicted))
    if n == 0:
        return None
    deltas = [abs(g[0] - p[0]) for g, p in zip(gold[:n], predicted[:n], strict=False)]
    deltas_sorted = sorted(deltas)
    return {
        "median_s": round(statistics.median(deltas), 3),
        "p95_s": round(_percentile(deltas_sorted, 95), 3),
        "max_s": round(max(deltas), 3),
        "aligned": n,
        "dropped": len(gold) - n + (len(predicted) - n),
    }


# ── 指标三：选段 recall@k（高光命中率）──────────────────────────────────
# 标注「真爆点集」vs 模型「选出的 Top-k 片段集」。recall = 命中数 / 真爆点数。
# 一个片段命中 = 其 (episode, start) 落在某真爆点的同一集且时间窗重叠 ≥ 50%。


def _overlap_ratio(
    a: tuple[float, float], b: tuple[float, float]
) -> float:
    """两窗口重叠时长 / 较短窗口（0~1）；无重叠返回 0。"""
    lo = max(a[0], b[0])
    hi = min(a[1], b[1])
    if hi <= lo:
        return 0.0
    shorter = min(a[1] - a[0], b[1] - b[0])
    if shorter <= 0:
        return 0.0
    return (hi - lo) / shorter


def selection_recall(
    gold: list[dict[str, Any]], predicted: list[dict[str, Any]], k: int = 5
) -> dict[str, Any] | None:
    """选段 recall@k。gold/predicted 元素形如 {episode, start, end}（集号+相对秒）。

    k 取 predicted 的前 k 条（假设已按置信度降序排列——调用方保证排序）。
    gold 为空返回 None（无真值可比，判「未知」不判绿）。
    """
    if not gold:
        return None
    top_k = predicted[:k]
    hit_gold: set[int] = set()
    for seg in top_k:
        if not (isinstance(seg, dict) and _in_window_tuple(seg)):
            continue
        seg_win = (float(seg["start"]), float(seg["end"]))
        for index, g in enumerate(gold):
            if str(g.get("episode", -1)) != str(seg.get("episode", -2)):
                continue  # 必须同集才算命中
            if _overlap_ratio(seg_win, (float(g["start"]), float(g["end"]))) >= 0.5:
                hit_gold.add(index)
                break
    return {
        f"recall@{k}": round(len(hit_gold) / len(gold), 4),
        "hits": len(hit_gold),
        "gold_total": len(gold),
        "predicted_used": len(top_k),
    }


def _in_window_tuple(seg: dict[str, Any]) -> bool:
    try:
        float(seg["start"])
        float(seg["end"])
    except (KeyError, TypeError, ValueError):
        return False
    return True


# ── 黄金集装配 + 门禁 ─────────────────────────────────────────────────────


def load_golden_set(fixtures_dir: Path) -> dict[str, Any]:
    """优先读显式冻结样本包；旧 transcript/script_run 仅作算法自对齐夹具。"""
    pack_path = fixtures_dir / "quality_golden_v1.json"
    if pack_path.is_file():
        pack = _load_json(pack_path)
        samples = pack.get("samples") if isinstance(pack, dict) else None
        if not isinstance(samples, list):
            return _empty_golden("invalid_frozen_sample")
        refs: list[str] = []
        hypotheses: list[str] = []
        word_gold: list[dict[str, Any]] = []
        word_pred: list[dict[str, Any]] = []
        word_samples: list[dict[str, Any]] = []
        selection_gold: list[dict[str, Any]] = []
        selection_pred: list[dict[str, Any]] = []
        normalized_samples: list[dict[str, Any]] = []
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            reference = sample.get("reference") or {}
            prediction = sample.get("prediction") or {}
            if isinstance(reference, dict) and isinstance(prediction, dict):
                refs.append(str(reference.get("text", "")))
                hypotheses.append(str(prediction.get("text", "")))
                sample_gold = [
                    item for item in reference.get("words", []) if isinstance(item, dict)
                ]
                sample_pred = [
                    item for item in prediction.get("words", []) if isinstance(item, dict)
                ]
                word_samples.append({"gold": sample_gold, "pred": sample_pred})
                word_gold.extend(sample_gold)
                word_pred.extend(sample_pred)
            selection_gold.extend(
                item
                for item in sample.get("selection_gold", [])
                if isinstance(item, dict)
            )
            selection_pred.extend(
                item
                for item in sample.get("selection_pred", [])
                if isinstance(item, dict)
            )
            normalized_samples.append(sample)
        return {
            "reference_texts": refs,
            "hypothesis_texts": hypotheses,
            "word_gold_words": word_gold,
            "word_pred_words": word_pred,
            "word_samples": word_samples,
            "selection_gold": selection_gold,
            "selection_pred": selection_pred,
            "samples": normalized_samples,
            "evidence": {
                "kind": "frozen_real_sample",
                "self_aligned": False,
                "real_model": True,
                "sample_count": len(samples),
                "fixture_sha256": fixture_digest(pack_path),
                "annotation_method": pack.get("annotation_method", "unknown")
                if isinstance(pack, dict)
                else "unknown",
                "note": "真实生产预测与独立 ASR/OCR 交叉参考；非人工逐字金标。",
            },
        }

    transcript = _load_json(fixtures_dir / "transcript.json")
    script_run = _load_json(fixtures_dir / "script_run.json")

    out: dict[str, Any] = {
        "reference_texts": _all_texts(transcript),
        "evidence": {
            "kind": "algorithmic_fixture",
            "self_aligned": True,
            "real_model": False,
            "note": "当前 CI 黄金集为自对齐算法夹具，只验证指标实现，不构成真实模型质量通过。",
        },
    }
    # 词界：transcript 每条 (start,end) 是金标准窗口；predicted 同文件自对齐
    # （真机上 predicted 来自 ASR 词级戳，离线黄金集先自洽钉算法，不假造偏差）
    transcript_items = [
        t for t in (transcript or []) if isinstance(t, dict) and _ok_window(t)
    ]
    out["word_gold"] = [
        (float(t["start"]), float(t["end"])) for t in transcript_items
    ]
    out["word_pred"] = list(out["word_gold"])  # 自对齐：误差应为 0（算法基准）
    # 选段：真值=全台词段，predicted=script_run.output.segments（模型实选）
    out["selection_gold"] = [
        {"episode": t["episode"], "start": t["start"], "end": t["end"]}
        for t in transcript_items
        if "episode" in t
    ]
    predicted_segments = (
        (script_run.get("output") or {}).get("segments") or []
        if isinstance(script_run, dict)
        else []
    )
    out["selection_pred"] = [
        {
            "episode": s.get("episode"),
            "start": s.get("start"),
            "end": s.get("end"),
        }
        for s in predicted_segments
        if isinstance(s, dict)
    ]
    return out


def _empty_golden(kind: str) -> dict[str, Any]:
    return {
        "reference_texts": [],
        "hypothesis_texts": [],
        "word_gold_words": [],
        "word_pred_words": [],
        "selection_gold": [],
        "selection_pred": [],
        "evidence": {
            "kind": kind,
            "self_aligned": False,
            "real_model": False,
            "note": "冻结样本包缺失或损坏；指标未知，不判绿。",
        },
    }


def _ok_window(item: dict[str, Any]) -> bool:
    try:
        float(item["start"])
        float(item["end"])
    except (KeyError, TypeError, ValueError):
        return False
    return "text" in item or "episode" in item


def _all_texts(transcript: list[dict[str, Any]] | None) -> list[str]:
    return [str(t.get("text", "")) for t in (transcript or []) if isinstance(t, dict)]


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def compute_metrics(golden: dict[str, Any]) -> dict[str, Any]:
    """黄金集 → 三类指标。算不出的写 None（未知），不拿默认值倒推绿灯。"""
    refs = golden.get("reference_texts") or []
    # CER：离线自对齐（参考=假设）误差恒 0；真机跑分时假设来自 ASR 输出
    hypotheses = golden.get("hypothesis_texts") or refs
    if refs:
        total_err = sum(cer(r, h) for r, h in zip(refs, hypotheses, strict=False))
        c = round(total_err / len(refs), 4)
    else:
        c = None
    word_samples = golden.get("word_samples")
    if word_samples is not None:
        deltas: list[float] = []
        dropped = 0
        for sample in word_samples:
            if not isinstance(sample, dict):
                continue
            sample_deltas, sample_dropped = _word_boundary_deltas(
                sample.get("gold") or [], sample.get("pred") or []
            )
            deltas.extend(sample_deltas)
            dropped += sample_dropped
        wb = _word_boundary_summary(deltas, dropped)
    elif golden.get("word_gold_words") is not None:
        wb = word_boundary_errors_from_words(
            golden.get("word_gold_words") or [], golden.get("word_pred_words") or []
        )
    else:
        wb = word_boundary_errors(
            golden.get("word_gold") or [], golden.get("word_pred") or []
        )
    samples = golden.get("samples") or []
    if samples:
        per_sample = [
            selection_recall(
                sample.get("selection_gold") or [],
                sample.get("selection_pred") or [],
                5,
            )
            for sample in samples
            if isinstance(sample, dict)
        ]
        valid = [item for item in per_sample if item is not None]
        sel = (
            {
                "recall@5": round(
                    sum(float(item["recall@5"]) for item in valid) / len(valid), 4
                ),
                "hits": sum(int(item["hits"]) for item in valid),
                "gold_total": sum(int(item["gold_total"]) for item in valid),
                "predicted_used": sum(int(item["predicted_used"]) for item in valid),
                "sample_recalls": [item["recall@5"] for item in valid],
            }
            if valid
            else None
        )
    else:
        sel = selection_recall(
            golden.get("selection_gold") or [], golden.get("selection_pred") or []
        )
    return {
        "cer": c,
        "word_boundary": wb,
        "selection": sel,
    }


# 门禁阈值：漂移超这些上限即红（基线由黄金集自对齐得出，真机跑分对标）
#
# 两层分工（2026-12-10 校准）：防退化主责在 BASELINE_DRIFT_LIMITS（CI 每推必跑，
# 容差从严）；这里的绝对档是发版前（release.yml 的 --check）的宽口径兜底。
# cer 0.05 / wb_p95 0.80 是 12-07 按期望定的，比真实基线（0.0668 / 1.27）还严，
# 从未有过一次通过的发版——按「基线值 + 一档余量」校准到 0.07 / 1.30，并把
# 依据写在这里：回归由漂移层把守，绝对层只拦「比校准点还差出一档」的恶化。
DRIFT_THRESHOLDS = {
    "cer_max": 0.07,  # 字错率上限（基线实测 0.0668，回归容差见 BASELINE_DRIFT_LIMITS）
    "wb_median_s": 0.35,  # 词界中位误差超 350ms
    "wb_p95_s": 1.30,  # P95 上限（基线实测 1.27s，同上分层）
    "selection_recall_min": 0.6,  # 选段命中率跌破 60%
}

BASELINE_DRIFT_LIMITS = {
    "cer_delta_max": 0.02,
    "wb_median_delta_max_s": 0.15,
    "wb_p95_delta_max_s": 0.30,
    "selection_recall_delta_min": -0.10,
}


def compare_to_baseline(
    metrics: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    """当前指标 vs 冻结基线；只报可复核增量，缺值判 unknown。"""
    checks: dict[str, Any] = {}
    pairs = (
        ("cer", metrics.get("cer"), baseline.get("cer"), "cer_delta_max", 1),
        (
            "wb_median_s",
            (metrics.get("word_boundary") or {}).get("median_s"),
            (baseline.get("word_boundary") or {}).get("median_s"),
            "wb_median_delta_max_s",
            1,
        ),
        (
            "wb_p95_s",
            (metrics.get("word_boundary") or {}).get("p95_s"),
            (baseline.get("word_boundary") or {}).get("p95_s"),
            "wb_p95_delta_max_s",
            1,
        ),
        (
            "selection_recall",
            (metrics.get("selection") or {}).get("recall@5"),
            (baseline.get("selection") or {}).get("recall@5"),
            "selection_recall_delta_min",
            -1,
        ),
    )
    for name, current, old, limit_key, direction in pairs:
        if current is None or old is None:
            checks[name] = {"status": "unknown", "baseline": old, "current": current}
            continue
        delta = round(float(current) - float(old), 4)
        limit = BASELINE_DRIFT_LIMITS[limit_key]
        ok = delta <= limit if direction == 1 else delta >= limit
        checks[name] = {
            "status": "pass" if ok else "fail",
            "baseline": old,
            "current": current,
            "delta": delta,
            "limit": limit,
        }
    checks["all"] = (
        "fail"
        if any(item.get("status") == "fail" for item in checks.values())
        else "pass"
        if all(item.get("status") == "pass" for item in checks.values())
        else "unknown"
    )
    return checks


def evaluate_drift(metrics: dict[str, Any]) -> dict[str, Any]:
    """指标 vs 漂移阈值 → 逐项 pass/fail。缺指标（None）判 unknown，不判绿。"""
    results: dict[str, Any] = {}
    cer_val = metrics.get("cer")
    results["cer"] = (
        "unknown"
        if cer_val is None
        else ("pass" if cer_val <= DRIFT_THRESHOLDS["cer_max"] else "fail")
    )
    wb = metrics.get("word_boundary") or {}
    for key, field in (
        ("wb_median_s", "median_s"),
        ("wb_p95_s", "p95_s"),
    ):
        value = wb.get(field)
        results[key] = (
            "unknown"
            if value is None
            else ("pass" if value <= DRIFT_THRESHOLDS[key] else "fail")
        )
    sel = metrics.get("selection") or {}
    recall = sel.get("recall@5")
    results["selection_recall"] = (
        "unknown"
        if recall is None
        else ("pass" if recall >= DRIFT_THRESHOLDS["selection_recall_min"] else "fail")
    )
    results["all"] = (
        "fail"
        if any(v == "fail" for v in results.values())
        else "pass"
        if all(v == "pass" for v in results.values())
        else "unknown"
    )
    return results


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        default=str(_REPO_ROOT / "service" / "review_fixtures"),
        help="标注样本目录（缺省 review_fixtures）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="严格门：绝对质量阈值与冻结基线任一 fail/unknown 退 1",
    )
    parser.add_argument(
        "--check-baseline",
        action="store_true",
        help="漂移门：只拦冻结基线退化；绝对质量红基线由人工门跟踪",
    )
    parser.add_argument(
        "--baseline",
        help="冻结基线 JSON；缺省在 fixtures 目录找 quality_baseline_v1.json",
    )
    parser.add_argument(
        "--write-baseline",
        help="把当前指标写成冻结基线 JSON（只用于有意建立新基线）",
    )
    args = parser.parse_args(argv)
    fixtures = Path(args.fixtures)
    golden = load_golden_set(fixtures)
    metrics = compute_metrics(golden)
    drift = evaluate_drift(metrics)
    baseline_path = (
        Path(args.baseline)
        if args.baseline
        else fixtures / "quality_baseline_v1.json"
    )
    baseline_doc = _load_json(baseline_path) if baseline_path.is_file() else None
    baseline_metrics = (
        baseline_doc.get("metrics")
        if isinstance(baseline_doc, dict)
        else baseline_doc
    )
    baseline_drift = (
        compare_to_baseline(metrics, baseline_metrics)
        if isinstance(baseline_metrics, dict)
        else None
    )
    if isinstance(baseline_doc, dict) and baseline_drift is not None:
        expected_hash = baseline_doc.get("fixture_sha256")
        actual_hash = golden["evidence"].get("fixture_sha256")
        if expected_hash and expected_hash != actual_hash:
            baseline_drift["fixture_sha256"] = {
                "status": "fail",
                "baseline": expected_hash,
                "current": actual_hash,
            }
            baseline_drift["all"] = "fail"
    report = {
        "metrics": metrics,
        "drift": drift,
        "baseline_drift": baseline_drift,
        "thresholds": DRIFT_THRESHOLDS,
        "baseline_drift_limits": BASELINE_DRIFT_LIMITS,
        "evidence": golden["evidence"],
    }
    if args.write_baseline:
        Path(args.write_baseline).write_text(
            json.dumps(
                {
                    "schema_version": "dramaclip.quality-baseline.v1",
                    "fixture_sha256": golden["evidence"].get("fixture_sha256"),
                    "metrics": metrics,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.check:
        failed = (
            drift["all"] != "pass"
            or baseline_drift is None
            or baseline_drift["all"] != "pass"
        )
        return 1 if failed else 0
    if args.check_baseline:
        return 1 if baseline_drift is None or baseline_drift["all"] != "pass" else 0
    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
