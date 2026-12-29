"""有效增量金标校准工具（离线）：对已有方案跑判官并导出人工复核表。

用法（service/ 目录下）：
  .venv\\Scripts\\python.exe tools\\increment_eval.py --limit 30 --out scratch/increment_eval
  .venv\\Scripts\\python.exe tools\\increment_eval.py --db <data.db> --project 剧名 --out scratch/increment_eval

输出：
- reports.json：逐方案完整 IncrementReport（可复现留档）；
- review_sheet.csv：人工标注表（human_label / human_note / human_viewpoint_clarity 待填）；
- README.txt：标注口径说明。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dramaclip.engines.narration import background_pack, increment  # noqa: E402
from dramaclip.infra import secrets  # noqa: E402
from dramaclip.infra.paths import data_root, db_path  # noqa: E402
from dramaclip.infra.storage import db as db_mod  # noqa: E402
from dramaclip.infra.storage.repos import analysis as analysis_repo  # noqa: E402
from dramaclip.infra.storage.repos import engine_configs as configs_repo  # noqa: E402

_REVIEW_COLUMNS = [
    "plan_id",
    "project_id",
    "mode",
    "angle",
    "judge_status",
    "judge_thesis",
    "viewpoint_clarity",
    "increment_units",
    "increment_ratio",
    "pure_retell_ratio",
    "ungrounded_external_claims",
    "issues",
    "hints",
    "narration",
    "human_label",
    "human_note",
    "human_viewpoint_clarity",
]

_README = """有效增量金标复核表说明
字段：
- judge_status / metrics / issues / hints：系统判官与代码校验输出（advisory 档）。
- narration：被评判的解说全文。
请人工填写后三列：
- human_label：pure_retell（纯复述/换词复述）| valid_increment（有有效增量）| risky（有风险：外部事实无依据/编造/可懂差）| unknown（拿不准）
- human_note：一句话理由（尤其标 risky 时写清哪句）
- human_viewpoint_clarity：1-5 分（5 能一句话说清立场并回扣剧情；1 通篇没有观点）
口径：只说原剧剧情、没有分析/观点/背景/对比/现实延伸 → pure_retell；
有基于剧情的分析或明确主观点、观点回扣剧情 → valid_increment；
外部事实没有背景资料依据、或明显编造 → risky。
注意：本表只评「有效增量」，不承诺平台审核或法律原创判定。
"""


def _load_settings(conn: sqlite3.Connection, settings_file: str) -> dict[str, str]:
    if settings_file:
        data = json.loads(Path(settings_file).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings 文件必须是 JSON 对象")
        return {str(key): str(value) for key, value in data.items()}
    values: dict[str, str] = {}
    try:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'llm.%' "
            "OR key = 'narration.increment_level'"
        ).fetchall()
        values = {str(key): str(value or "") for key, value in rows}
    except sqlite3.OperationalError:
        values = {}
    # 与生产同一条取密钥链：启用中的 engine_configs 优先于旧 settings 副本；
    # 密钥已加密，连接必须已 attach secrets.key（main 里先 attach 再 load）。
    try:
        enabled = configs_repo.get_enabled(conn, "llm")
    except sqlite3.OperationalError:
        enabled = None
    if enabled is not None:
        values["llm.base_url"] = str(enabled.get("base_url") or "")
        values["llm.model"] = str(enabled.get("model") or "")
        values["llm.api_key"] = configs_repo.get_secret(conn, str(enabled["id"]))
    if not any(key.startswith("llm.") and value for key, value in values.items()):
        env_map = {
            "llm.base_url": os.environ.get("LLM_BASE_URL", ""),
            "llm.api_key": os.environ.get("LLM_API_KEY", ""),
            "llm.model": os.environ.get("LLM_MODEL", ""),
        }
        if any(env_map.values()):
            values.update({key: value for key, value in env_map.items() if value})
    return values


def _plan_text(plan_data: dict[str, Any]) -> str:
    texts = [
        str(item.get("text") or "").strip()
        for item in plan_data.get("narration_texts") or []
        if isinstance(item, dict)
    ]
    return "\n".join(text for text in texts if text)


def _duration_of(plan_data: dict[str, Any], text: str) -> float:
    total = 0.0
    for seg in plan_data.get("timeline") or []:
        if not isinstance(seg, dict):
            continue
        try:
            total += max(0.0, float(seg.get("end") or 0.0) - float(seg.get("start") or 0.0))
        except (TypeError, ValueError):
            continue
    return total if total > 0 else len(text.strip()) / 3.4


def _source_context(conn: sqlite3.Connection, plan_data: dict[str, Any]) -> str:
    episode_ids = sorted(
        {
            str(seg.get("episode_id") or "")
            for seg in plan_data.get("timeline") or []
            if isinstance(seg, dict) and seg.get("episode_id")
        }
    )
    lines: list[str] = []
    for episode_id in episode_ids:
        try:
            record = analysis_repo.get(conn, episode_id)
        except Exception:  # noqa: BLE001 - 缺分析记录只少依据上下文
            continue
        if record is None:
            continue
        try:
            segments = json.loads(str(record.get("asr_segments") or "[]"))
        except (TypeError, ValueError):
            continue
        for seg in segments if isinstance(segments, list) else []:
            if isinstance(seg, dict):
                text = str(seg.get("text") or "").strip()
                if text:
                    lines.append(text)
    return "\n".join(lines)


def _iter_plans(
    conn: sqlite3.Connection,
    *,
    project: str = "",
    plan_ids: list[str] | None = None,
    modes: set[str] | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if plan_ids:
        clauses.append(f"id IN ({','.join('?' for _ in plan_ids)})")
        params.extend(plan_ids)
    if project:
        clauses.append("project_id = ?")
        params.append(project)
    if modes:
        clauses.append(f"narration_mode IN ({','.join('?' for _ in modes)})")
        params.extend(sorted(modes))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT id, project_id, narration_mode, angle, plan_data, defects_json "
        f"FROM narration_plans {where} ORDER BY created_at DESC, id LIMIT ?"
    )
    params.append(max(1, limit))
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            plan_data = json.loads(row[4] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(plan_data, dict) or plan_data.get("mode") == "raw_clip":
            continue
        if not _plan_text(plan_data):
            continue
        out.append(
            {
                "id": str(row[0]),
                "project_id": str(row[1]),
                "mode": str(row[2] or ""),
                "angle": str(row[3] or ""),
                "plan_data": plan_data,
            }
        )
    return out


def _pack_of(conn: sqlite3.Connection, project_id: str) -> list[dict[str, str]]:
    row = conn.execute(
        "SELECT settings FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    if row is None:
        return []
    try:
        settings = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        return []
    if not isinstance(settings, dict):
        return []
    return background_pack.parse_pack(settings.get(background_pack.SETTINGS_KEY))


def evaluate_plans(
    conn: sqlite3.Connection,
    settings: dict[str, str],
    *,
    project: str = "",
    plan_ids: list[str] | None = None,
    modes: set[str] | None = None,
    limit: int = 30,
    level: str = increment.LEVEL_ADVISORY,
) -> list[dict[str, Any]]:
    """读取方案并逐条跑有效增量判官；返回 reports.json 形状的列表。"""
    pack_cache: dict[str, list[dict[str, str]]] = {}
    results: list[dict[str, Any]] = []
    for item in _iter_plans(
        conn, project=project, plan_ids=plan_ids, modes=modes, limit=limit
    ):
        plan_data = item["plan_data"]
        text = _plan_text(plan_data)
        project_id = item["project_id"]
        if project_id not in pack_cache:
            pack_cache[project_id] = _pack_of(conn, project_id)
        try:
            client = increment.client_for(settings, site="有效增量")
            report = increment.increment_check(
                text,
                client,
                background_pack_items=pack_cache[project_id],
                source_context=_source_context(conn, plan_data),
                retell_passed=True,
                duration_s=_duration_of(plan_data, text),
                level=level,
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败记 untested 继续跑批
            report = increment.untested_report(level, str(exc)[:120])
        results.append(
            {
                "plan_id": item["id"],
                "project_id": project_id,
                "mode": item["mode"],
                "angle": item["angle"],
                "narration": text,
                "increment": report.to_json(),
            }
        )
    return results


def write_outputs(out_dir: Path, reports: list[dict[str, Any]]) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    reports_path = out_dir / "reports.json"
    reports_path.write_text(
        json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sheet_path = out_dir / "review_sheet.csv"
    with sheet_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_REVIEW_COLUMNS)
        writer.writeheader()
        for entry in reports:
            inc = entry.get("increment") or {}
            metrics = inc.get("metrics") or {}
            writer.writerow(
                {
                    "plan_id": entry.get("plan_id", ""),
                    "project_id": entry.get("project_id", ""),
                    "mode": entry.get("mode", ""),
                    "angle": entry.get("angle", ""),
                    "judge_status": inc.get("status", ""),
                    "judge_thesis": inc.get("thesis", ""),
                    "viewpoint_clarity": metrics.get("viewpoint_clarity", ""),
                    "increment_units": metrics.get("increment_units", ""),
                    "increment_ratio": metrics.get("increment_ratio", ""),
                    "pure_retell_ratio": metrics.get("pure_retell_ratio", ""),
                    "ungrounded_external_claims": metrics.get(
                        "ungrounded_external_claims", ""
                    ),
                    "issues": "；".join(
                        f"{issue.get('rule', '')}: {issue.get('impact', '')}"
                        for issue in inc.get("issues") or []
                        if isinstance(issue, dict)
                    )[:500],
                    "hints": "；".join(str(item) for item in inc.get("rewrite_hints") or [])[:300],
                    "narration": entry.get("narration", ""),
                    "human_label": "",
                    "human_note": "",
                    "human_viewpoint_clarity": "",
                }
            )
    (out_dir / "README.txt").write_text(_README, encoding="utf-8")
    return reports_path, sheet_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="有效增量金标校准：对已有方案跑判官并导出复核表")
    parser.add_argument("--db", default="", help="sqlite 数据库路径；缺省用数据目录 data.db")
    parser.add_argument("--settings", default="", help="含 llm.* 配置的 JSON 文件")
    parser.add_argument("--project", default="", help="只评该项目 id")
    parser.add_argument("--id", action="append", default=[], help="指定 plan_id，可重复")
    parser.add_argument("--mode", action="append", default=[], help="指定模式，可重复")
    parser.add_argument("--limit", type=int, default=30, help="最多评估多少条方案")
    parser.add_argument(
        "--level", default=increment.LEVEL_ADVISORY,
        choices=list(increment.LEVELS), help="评判档位（默认 advisory）",
    )
    parser.add_argument("--out", default="scratch/increment_eval", help="输出目录")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_file = Path(args.db) if args.db else db_path(data_root())
    if not db_file.is_file():
        print(f"数据库不存在：{db_file}（用 --db 指定 data.db）")
        return 2
    conn = db_mod.connect(db_file)
    try:
        secrets.attach(conn, db_file.parent)
        db_mod.migrate(conn)
        settings = _load_settings(conn, args.settings)
        from dramaclip.engines.semantic.llm_client import LlmConfig

        if not LlmConfig.from_settings(settings).configured:
            print("未找到可用 LLM 配置（settings 表 llm.* / --settings / LLM_* 环境变量）")
            return 2
        reports = evaluate_plans(
            conn,
            settings,
            project=args.project,
            plan_ids=list(args.id or []),
            modes=set(args.mode or []),
            limit=args.limit,
            level=args.level,
        )
    finally:
        conn.close()
    reports_path, sheet_path = write_outputs(Path(args.out), reports)
    ok = sum(1 for item in reports if (item.get("increment") or {}).get("status") == "ok")
    print(f"已评估 {len(reports)} 条（ok {ok} 条）")
    print(f"报告：{reports_path}")
    print(f"复核表：{sheet_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
