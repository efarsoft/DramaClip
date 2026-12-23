r"""吸引力与出片健康只读体检（合并方案 T3-0 / 实施案 M0）。

对一批 ``narration_plans`` / ``export_jobs`` 输出：

1. 交付健康：方案状态、缺陷快照、导出状态与错误关键词分布（回答「现在卡在哪」）；
2. 八项吸引力结构指标：能纯读 ``plan_data`` 判的给 pass/fail，需要抽帧、评分表
   或 M3 埋点（package_id / sfx 落库）的明确标 unknown，不伪造 0/1。

**只读**：以 SQLite ``mode=ro`` 打开，不写库、不改数据、不进 CI。WAL 库若被占用，
请先把 ``data.db`` / ``data.db-wal`` / ``data.db-shm`` 复制到临时目录再对副本运行。

用法（仓库根）::

    .\\service\\.venv\\Scripts\\python.exe scripts\\attract_report.py
    .\\service\\.venv\\Scripts\\python.exe scripts\\attract_report.py --db X:\\copy.db --json
    .\\service\\.venv\\Scripts\\python.exe scripts\\attract_report.py --project <id> --limit 50
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# 导出错误 → 稳定原因桶（与 api/export.py 的 reason 常量对齐；仅用于本地归类）。
# 顺序即优先级：环境/配置类（可行动且措辞稳定）在前，内容类用精确短语——
# 不能用裸「旁白/文案」，否则「旁白 hook-1 合成失败（TTS 音色错误）」会被误判成缺文案。
_ERROR_BUCKETS = (
    ("auth", ("401", "403", "unauthorized", "鉴权", "api key", "api_key")),
    ("quota", ("quota", "额度", "余额", "429", "rate limit")),
    ("disk", ("disk", "磁盘", "no space")),
    (
        "voice_unavailable",
        (
            "voice_unavailable", "音色", "预置音色", "固定音色", "克隆", "参考音",
            "kokoro", "配音模型", "语音合成", "tts",
        ),
    ),
    ("missing_copy", ("missing_copy", "没有解说文案", "缺少解说文案", "缺少文案", "文案为空", "解说文案为空")),
    ("empty_timeline", ("empty_timeline", "时间轴为空", "空时间轴")),
    ("plan_defect", ("plan_defect", "不可渲染", "开场不足")),
    ("ffmpeg", ("ffmpeg", "渲染失败", "编码失败")),
)

# 吸引力指标 key → 中文名。unknown 表示当前数据无法纯 JSON 判定。
_ATTRACTION_LABELS = {
    "first_frame": "首帧非黑场（需抽帧）",
    "hook_3s": "前 3 秒有钩子段",
    "hook_score": "首句 hook_power≥7（需评分落库）",
    "change_10s": "前 10 秒有变化（≥2 段）",
    "density_15s": "情绪/节奏变化密度（需情绪标签）",
    "subtitle_emphasis": "字幕有强调（预设/花字区间）",
    "sfx_hits": "有音效卡点（需 sfx 落库）",
    "ending": "结尾有收尾文本（不判句中截断）",
}


def default_db() -> Path | None:
    """按显式环境变量 → 开发机仓库 data → 安装版 APPDATA 的顺序找库；只判断不建目录。"""
    candidates: list[Path] = []
    env_dir = os.environ.get("DRAMACLIP_DATA_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir) / "data.db")
    candidates.append(ROOT / "data" / "data.db")
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        candidates.append(Path(appdata) / "DramaClip" / "data.db")
    for path in candidates:
        if path.is_file():
            return path
    return None


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _find_key(obj: Any, wanted: set[str], max_depth: int = 6) -> Any:
    """深度优先找第一个名字命中的键；plan_data 是无 schema 演进的 JSON，宽松探测。"""
    if max_depth < 0:
        return None
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in wanted and value not in (None, "", [], {}):
                return value
        for value in obj.values():
            found = _find_key(value, wanted, max_depth - 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj[:50]:
            found = _find_key(item, wanted, max_depth - 1)
            if found is not None:
                return found
    return None


def _duration(seg: dict[str, Any]) -> float:
    try:
        return float(seg.get("end", 0)) - float(seg.get("start", 0))
    except (TypeError, ValueError):
        return 0.0


def _ending_text(plan: dict[str, Any]) -> str:
    timeline = plan.get("timeline") or []
    if not timeline:
        return ""
    last = timeline[-1] if isinstance(timeline[-1], dict) else {}
    narration_id = last.get("narration_id")
    if narration_id:
        for item in plan.get("narration_texts") or []:
            if isinstance(item, dict) and item.get("id") == narration_id:
                return str(item.get("text") or "").strip()
    return str(last.get("subtitle_text") or "").strip()


def attraction_metrics(plan: dict[str, Any], exports: list[sqlite3.Row]) -> dict[str, tuple[str, str]]:
    """返回 {指标: (pass|fail|unknown, 证据)}。只做可由 JSON 支撑的判断。"""
    result: dict[str, tuple[str, str]] = {}
    timeline = [s for s in (plan.get("timeline") or []) if isinstance(s, dict)]
    total = sum(_duration(s) for s in timeline)

    # 1) 黑场必须解码抽帧，纯 plan_data 无法判定。
    result["first_frame"] = ("unknown", "需 ffmpeg blackdetect/抽帧，脚本不读媒体")

    # 2) 前 3 秒钩子：首段是旁白或原声且时长够。
    if not timeline:
        result["hook_3s"] = ("fail", "空时间轴")
    else:
        first = timeline[0]
        audio = str(first.get("audio") or "")
        dur = _duration(first)
        if audio in {"narration", "original"} and dur >= 1.5:
            result["hook_3s"] = ("pass", f"首段 {audio} {dur:.1f}s")
        else:
            result["hook_3s"] = ("fail", f"首段 {audio or '?'} {dur:.1f}s")

    # 3) hook 评分：评分可能在独立列/表；plan_data 内只做尽力探测。
    hook_score = _find_key(plan, {"hook_power", "hook_score"})
    if isinstance(hook_score, (int, float)):
        result["hook_score"] = ("pass" if hook_score >= 7 else "fail", f"hook_power={hook_score}")
    else:
        result["hook_score"] = ("unknown", "评分未落在 plan_data，需 join 评分表/导出埋点")

    # 4) 前 10 秒变化：与 [0,10) 相交的段数。
    early = [s for s in timeline if float(s.get("start", 0)) < 10 and float(s.get("end", 0)) > 0]
    result["change_10s"] = (
        "pass" if len(early) >= 2 else "fail",
        f"前 10s 相交 {len(early)} 段",
    )

    # 5) 情绪密度：依赖 emotion_label；没有标签就不猜。
    labels = [str(s.get("emotion_label") or "") for s in timeline]
    if not any(labels):
        result["density_15s"] = ("unknown", "时间轴无 emotion_label")
    else:
        changes = sum(1 for a, b in zip(labels, labels[1:], strict=False) if a and b and a != b)
        result["density_15s"] = (
            "pass" if total < 15 or changes >= max(1, int(total // 15)) else "fail",
            f"情绪切换 {changes} 次 / {total:.0f}s",
        )

    # 6) 字幕强调：导出预设，或 plan_data 内花字/强调结构。
    preset = next(
        (str(r["subtitle_preset"]) for r in exports if r["subtitle_preset"]),
        "",
    )
    emphasis_blob = _find_key(plan, {"span_emotions", "emphasis", "keyword_spans"})
    if preset and preset not in {"default", "clean", "clean-narrative"}:
        result["subtitle_emphasis"] = ("pass", f"预设 {preset}")
    elif emphasis_blob is not None:
        result["subtitle_emphasis"] = ("pass", "plan_data 含强调区间")
    elif preset:
        result["subtitle_emphasis"] = ("fail", f"预设 {preset}，无关键词放大")
    else:
        result["subtitle_emphasis"] = ("unknown", "无导出预设且无强调区间字段")

    # 7) 音效卡点：sfx 事件是否落库（当前 plan_data 未必持久化）。
    sfx = _find_key(plan, {"sfx", "sfx_events", "sound_events"})
    if isinstance(sfx, list):
        result["sfx_hits"] = ("pass" if sfx else "fail", f"{len(sfx)} 个音效事件")
    else:
        result["sfx_hits"] = ("unknown", "sfx 未写入 plan_data（M3 埋点后可量）")

    # 8) 结尾文本：只判断有没有收尾文案；是否落在原声句中间需音频/ASR，不臆断。
    ending = _ending_text(plan)
    if ending:
        result["ending"] = ("pass", f"收尾文本 {min(len(ending), 20)} 字")
    elif timeline and str(timeline[-1].get("audio") or "") == "original":
        result["ending"] = ("unknown", "末段为原声，句中截断需音频判定")
    else:
        result["ending"] = ("fail", "末段无字幕/旁白文本")

    return result


def bucket_error(text: str) -> str:
    low = (text or "").lower()
    for bucket, needles in _ERROR_BUCKETS:
        if any(n.lower() in low for n in needles):
            return bucket
    return "other"


def _parse_json(raw: Any) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def run(db_path: Path, project_id: str | None, limit: int | None) -> dict[str, Any]:
    conn = connect_readonly(db_path)
    try:
        plan_cols = {r[1] for r in conn.execute("PRAGMA table_info(narration_plans)")}
        export_cols = {r[1] for r in conn.execute("PRAGMA table_info(export_jobs)")}

        sql = "SELECT * FROM narration_plans"
        params: list[Any] = []
        if project_id:
            sql += " WHERE project_id = ?"
            params.append(project_id)
        sql += " ORDER BY created_at DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        plan_rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        export_by_plan: dict[str, list[sqlite3.Row]] = {}
        if "narration_plan_id" in export_cols:
            esql = "SELECT * FROM export_jobs"
            eparams: list[Any] = []
            if project_id:
                esql += " WHERE project_id = ?"
                eparams.append(project_id)
            for row in conn.execute(esql, eparams).fetchall():
                export_by_plan.setdefault(str(row["narration_plan_id"]), []).append(row)
    finally:
        conn.close()

    status_counter: Counter[str] = Counter()
    mode_counter: Counter[str] = Counter()
    defect_counter: Counter[str] = Counter()
    export_status: Counter[str] = Counter()
    error_buckets: Counter[str] = Counter()
    metric_counts: dict[str, Counter[str]] = {k: Counter() for k in _ATTRACTION_LABELS}
    weak: dict[str, list[str]] = {k: [] for k in _ATTRACTION_LABELS}
    parse_errors: list[str] = []

    for row in plan_rows:
        plan_id = str(row.get("id") or "")
        status_counter[str(row.get("status") or "?")] += 1
        mode_counter[str(row.get("narration_mode") or "?")] += 1

        defects = _parse_json(row.get("defects_json")) if "defects_json" in plan_cols else None
        if isinstance(defects, list):
            for item in defects:
                code = item.get("rule_id") or item.get("code") or (
                    str(item)[:40] if not isinstance(item, dict) else "defect"
                )
                defect_counter[str(code)] += 1

        for erow in export_by_plan.get(plan_id, []):
            export_status[str(erow["status"])] += 1
            err = str(erow["error"] or "") if "error" in erow.keys() else ""
            if err and str(erow["status"]) in {"failed", "rejected"}:
                error_buckets[bucket_error(err)] += 1

        plan = _parse_json(row.get("plan_data"))
        if not isinstance(plan, dict):
            parse_errors.append(plan_id[:8])
            continue

        metrics = attraction_metrics(plan, export_by_plan.get(plan_id, []))
        for key, (state, _detail) in metrics.items():
            metric_counts[key][state] += 1
            if state == "fail" and len(weak[key]) < 8:
                weak[key].append(plan_id[:8])

    unknown_heavy = [
        _ATTRACTION_LABELS[k]
        for k, c in metric_counts.items()
        if len(plan_rows) and c["unknown"] / max(1, sum(c.values())) >= 0.8
    ]

    return {
        "db": str(db_path),
        "plans_total": len(plan_rows),
        "parse_errors": parse_errors,
        "plan_status": dict(status_counter),
        "modes": dict(mode_counter.most_common()),
        "defect_codes": dict(defect_counter.most_common()),
        "export_status": dict(export_status),
        "export_error_buckets": dict(error_buckets.most_common()),
        "attraction": {k: dict(v) for k, v in metric_counts.items()},
        "weak_examples": weak,
        "data_gaps": unknown_heavy,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 吸引力 / 出片健康只读体检")
    lines.append("")
    lines.append(f"- 数据库：`{report['db']}`（只读）")
    lines.append(f"- 方案数：**{report['plans_total']}**")
    if report["parse_errors"]:
        lines.append(f"- plan_data 解析失败：{len(report['parse_errors'])}（{', '.join(report['parse_errors'][:5])}）")
    lines.append("")

    def table(title: str, mapping: dict[str, Any]) -> None:
        lines.append(f"## {title}")
        lines.append("")
        if not mapping:
            lines.append("_无数据_")
        else:
            lines.append("| 项 | 数量 |")
            lines.append("| --- | ---: |")
            for key, value in mapping.items():
                lines.append(f"| `{key}` | {value} |")
        lines.append("")

    table("方案状态", report["plan_status"])
    table("模式分布", report["modes"])
    table("缺陷快照码（defects_json）", report["defect_codes"])
    table("导出任务状态", report["export_status"])
    table("导出失败原因桶", report["export_error_buckets"])

    lines.append("## 八项吸引力指标")
    lines.append("")
    lines.append("| 指标 | ✅ pass | ❌ fail | ❔ unknown | 弱项方案（前 8） |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for key, label in _ATTRACTION_LABELS.items():
        counts = report["attraction"].get(key, {})
        examples = ", ".join(report["weak_examples"].get(key, [])) or "—"
        lines.append(
            f"| {label} | {counts.get('pass', 0)} | {counts.get('fail', 0)} "
            f"| {counts.get('unknown', 0)} | {examples} |"
        )
    lines.append("")

    if report["data_gaps"]:
        lines.append("## 数据缺口（unknown ≥80%）")
        lines.append("")
        for label in report["data_gaps"]:
            lines.append(f"- {label}：当前库无可靠字段，需抽帧、评分 join 或 M3 埋点后才能量化。")
        lines.append("")

    lines.append("> 本报告为只读快照，不构成门禁；行业阈值见《成片吸引力与提示词合并方案》§2.5，均待回流校准。")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="吸引力与出片健康只读体检（T3-0/M0）")
    parser.add_argument("--db", type=Path, default=None, help="SQLite 路径；缺省自动定位开发/安装库")
    parser.add_argument("--project", default=None, help="只看指定 project_id")
    parser.add_argument("--limit", type=int, default=None, help="只看最近 N 条方案")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而非 Markdown")
    args = parser.parse_args()

    db_path = args.db or default_db()
    if db_path is None or not db_path.is_file():
        print("未找到数据库，请用 --db 指定（WAL 占用时先复制 db/wal/shm 到临时目录）。", file=sys.stderr)
        return 2

    report = run(db_path, args.project, args.limit)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
