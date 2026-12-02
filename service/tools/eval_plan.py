"""M0 规划评测协议固化：一条命令跑「同角度严格对拍」。

背景（specs/2026-11-29-m0-trace-usage-implementation.md 与
docs/research/2026-11-30-m0-retell-feedback-baseline.md）：提示词版本迭代
的判据是「硬违反率 / 复述通过率 / token」三数，此前靠临时脚本逐批跑——
角度每批不同，只能看方向。本工具把协议固化成两条命令：

    # 版本 A（首次）：选题并冻结 angles.json，再跑全链批
    python -m tools.eval_plan run --db data/eval/frozen_a/data.db \
        --project <id> --modes full_narration,cross_narration --k 3 \
        --out data/eval/frozen_a

    # 版本 B（对照）：同一库同一 angles.json，只换了提示词
    python -m tools.eval_plan run --db data/eval/frozen_b/data.db ... --angles <A 的 angles.json>

角度冻结经 settings 的 ``_frozen_briefs_json`` 注入
（``angles.select_angles`` 顶部回放，不走 LLM）——严格 A/B 只剩提示词一个变量。
复述判据支持双裁：默认裁判 + 降温第二裁，严格通过=两裁都过。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dramaclip.engines.narration import angles
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration.models import PlanData
from dramaclip.engines.narration.retell import retell_check
from dramaclip.engines.semantic.llm_client import client_for
from dramaclip.flows import plan_runner
from dramaclip.infra import config
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier


class _NoopExecutor:
    """评测态执行池：预合成入队直接丢弃（M0 协议：只测规划不测预热）。"""

    class _Future:
        def result(self) -> None:
            return None

    def submit(self, fn: Any, *args: Any, **kwargs: Any) -> _NoopExecutor._Future:
        return _NoopExecutor._Future()

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        return None


class _NullJobStore:
    """评测态任务账：只接住 mark_* 调用，不落库（评测有自己的 run 产物）。"""

    def create(self, job_type: str, ref_id: str | None = None) -> str:
        return "eval"

    def mark_running(self, job_id: str) -> None:
        pass

    def mark_completed(self, job_id: str) -> None:
        pass

    def mark_failed(self, job_id: str, error: str) -> None:
        pass

    def mark_cancelled(self, job_id: str) -> None:
        pass

    def set_progress(self, job_id: str, percent: float, label: str = "") -> None:
        pass

    def append_detail(self, job_id: str, detail: str) -> None:
        print(f"  [detail] {detail}", file=sys.stderr)

    def get(self, job_id: str) -> dict[str, Any] | None:
        # presynth 看门线程（launch_threaded_job._watch）查终态：评测态直接回
        # 已完成——假账本没有真账可查，缺这个方法会炸掉看门线程（日志噪声）。
        return {"id": job_id, "status": "completed"}

    def list_recent(
        self, *, limit: int = 50, active_only: bool = False
    ) -> list[dict[str, Any]]:
        # 预合成入队守卫（_front_busy）与跨片避重预取走这里：评测态返回空表
        # ——没有前台作业在跑、没有既往稿基准。
        return []


def _build_settings(conn: sqlite3.Connection, project_id: str) -> dict[str, str]:
    settings = dict(config.load(conn))
    for key, value in projects_repo.get_settings(conn, project_id).items():
        if value is not None:
            settings[str(key)] = str(value)
    return {str(key): str(value) for key, value in settings.items()}


def _project_name(conn: sqlite3.Connection, project_id: str) -> str:
    row = conn.execute(
        "SELECT name FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    if row is None:
        raise SystemExit(f"项目不存在于该库: {project_id}")
    return str(row["name"])


def _episode_inputs(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    return [
        episode
        for episode in episodes_repo.list_by_project(conn, project_id)
        if episode["status"] == "done"
    ]


def _select_and_freeze(
    modes: list[str],
    k: int,
    settings: dict[str, str],
    episode_inputs: list[dict[str, Any]],
    out_dir: Path,
    angles_path: Path | None,
) -> dict[str, list[dict[str, Any]]]:
    """选题并冻结：给了 angles 文件就复用，否则现选并落盘（供对照版复用）。

    ``episode_inputs`` 必须是 ``_inject_run_settings`` 组装过的跨集输入
    （带转写行），不是裸集行——此前用裸行跑出「无米下锅」就是这里。
    """
    by_mode: dict[str, list[dict[str, Any]]]
    if angles_path is not None and angles_path.is_file():
        loaded = json.loads(angles_path.read_text(encoding="utf-8"))
        by_mode = {str(mode): list(items) for mode, items in loaded.items()}
        print(f"角度：复用冻结集 {angles_path}")
        return by_mode
    by_mode = {}

    for mode in modes:
        briefs = angles.select_angles(
            mode,
            mode_label=narration_pipeline.MODE_LABELS.get(mode, mode),
            k=k,
            episode_inputs=episode_inputs,
            settings=settings,
            excluded=[],
        )
        by_mode[mode] = [brief.model_dump() for brief in briefs]
        print(f"  冻结选题: {mode} {len(by_mode[mode])} 条角度")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "angles.json"
    target.write_text(json.dumps(by_mode, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"角度集已冻结: {target}（对照版用 --angles 复用它）")
    return by_mode


def _run_batch(
    conn: sqlite3.Connection,
    project_id: str,
    modes: list[str],
    k: int,
    settings: dict[str, str],
    data_dir: Path,
) -> tuple[str, list[dict[str, Any]]]:
    """跑生产 plan_runner 全链（评分/预合成按 M0 协议关掉），返回 (job_id, plans)。"""
    # M0 协议：尾部评分是一次额外 LLM 往返，不属于「规划」三数——运行期关掉
    # （setattr 形态：评测工具对生产模块的运行期替换，不进静态成员图）
    plan_runner._score_batch = lambda *args, **kwargs: None  # type: ignore[attr-defined]

    ctx: Any = SimpleNamespace(
        conn=conn,
        settings=settings,
        job_store=_NullJobStore(),
        executor=_NoopExecutor(),
        cancel_events={},
        notifier=Notifier(lambda params: None),
        data_dir=data_dir,
        work_dir=data_dir / "cache",
        analysis_runtime=None,
    )

    episodes = [
        episode
        for episode in episodes_repo.list_by_project(conn, project_id)
        if episode["status"] == "done"
    ]
    job_id = f"eval-{int(time.time())}"
    cancel = threading.Event()
    plan_runner._run_plan_variants(
        ctx, job_id, project_id, episodes, modes, k, [], False, cancel
    )
    rows = list(plans_repo.list_by_batch(conn, project_id, job_id))
    return job_id, rows


def _plans_of(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], PlanData]]:
    out = []
    for row in rows:
        data = row.get("plan_data")
        plan = (
            PlanData.model_validate(json.loads(data))
            if isinstance(data, str)
            else PlanData.model_validate(data)
        )
        out.append((row, plan))
    return out


class _JudgeClient:
    """给裁判注入固定温度的客户端壳（评测双裁的第二裁用）。"""

    def __init__(self, inner: Any, temperature: float) -> None:
        self._inner = inner
        self._temperature = temperature

    def chat_json(self, system: str, user: str, temperature: float | None = None) -> Any:
        return self._inner.chat_json(system, user, temperature=self._temperature)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _retell_plans(
    plans: list[tuple[dict[str, Any], PlanData]],
    settings: dict[str, str],
    judges: int,
    judge2_temp: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    client = client_for(settings)
    for row, plan in plans:
        text = "\n".join(item.text for item in plan.narration_texts)
        if not text.strip():
            continue
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        versions: list[tuple[int, Any]] = [(1, client)]
        if judges >= 2:
            versions.append((2, _JudgeClient(client, judge2_temp)))
        for judge, judge_client in versions:
            report = retell_check(text, judge_client)
            rows.append({
                "job_id": str(row["id"]),
                "plan_id": str(row["id"]),
                "angle": row.get("angle"),
                "judge": judge,
                "text_sha": sha,
                "round": 1,
                "passed": report.passed,
                "confusions": len(report.confusions),
                "reasons": report.reasons,
                "answers": report.answers,
                "goal_gap": report.goal_gap or "",
                "suspense_gap": report.suspense_gap or "",
                "ts": time.time(),
            })
    return rows


def _sum_tokens(logs_dir: Path, job_id: str) -> int:
    total = 0
    if not logs_dir.is_dir():
        return 0
    for path in logs_dir.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        trace = payload.get("trace") or {}
        if str(trace.get("job_id") or "") != job_id:
            continue
        usage = trace.get("usage") or {}
        total += int(usage.get("total_tokens") or 0)
    return int(total)


def _cmd_run(args: argparse.Namespace) -> int:
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    project_id = args.project
    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    k = args.k
    data_dir = Path(args.db).resolve().parent
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = _build_settings(conn, project_id)
    settings["_project_name"] = _project_name(conn, project_id)
    episodes = _episode_inputs(conn, project_id)

    # 组跨集输入（项目名/题材/转写/风格指令）——选题与全链共用同一份
    import dramaclip.flows.narration as flows_narration

    ctx0: Any = SimpleNamespace(
        conn=conn,
        settings=settings,
        notifier=Notifier(lambda params: None),
        data_dir=data_dir,
        work_dir=data_dir / "cache",
    )
    episode_inputs = flows_narration._inject_run_settings(ctx0, settings, episodes, modes)

    settings["_frozen_briefs_json"] = json.dumps(
        _select_and_freeze(
            modes, k, settings, episode_inputs, out_dir,
            Path(args.angles).resolve() if args.angles else out_dir / "angles.json",
        ),
        ensure_ascii=False,
    )

    job_id, rows = _run_batch(conn, project_id, modes, k, settings, data_dir)
    plans = _plans_of(rows)
    print(f"批完成: job={job_id}，方案 {len(plans)} 条")
    retell_rows = _retell_plans(plans, settings, args.judges, args.judge2_temp)
    (out_dir / "retells.json").write_text(
        json.dumps(retell_rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    by_judge: dict[int, list[dict[str, Any]]] = {}
    for row in retell_rows:
        by_judge.setdefault(int(row["judge"]), []).append(row)
    total_tokens = _sum_tokens(data_dir / "logs" / "llm", job_id)
    for judge, judge_rows in sorted(by_judge.items()):
        passed = sum(1 for r in judge_rows if r["passed"])
        conf = [r["confusions"] for r in judge_rows]
        print(
            f"裁判{judge}: 通过 {passed}/{len(judge_rows)}，"
            f"卡点均值 {sum(conf) / max(len(conf), 1):.1f}"
        )
    strict = 0
    if args.judges >= 2 and 1 in by_judge and 2 in by_judge:
        first = {r["plan_id"]: r["passed"] for r in by_judge[1]}
        second = {r["plan_id"]: r["passed"] for r in by_judge[2]}
        strict = sum(1 for pid in first if first[pid] and second.get(pid))
        print(f"严格通过（双裁都过）: {strict}/{len(first)}")
    print(
        f"总 token: {total_tokens}，"
        f"单方案 {total_tokens // max(len(plans), 1)}，"
        f"每通过方案（裁判1）{total_tokens // max(sum(1 for r in by_judge.get(1, []) if r['passed']), 1)}"
    )
    conn.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools.eval_plan", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="M0 协议批：冻结角度 → 生产 plan_runner 全链 → 复述评测")
    run.add_argument("--db", required=True, help="评测用库副本路径（不动真实库）")
    run.add_argument("--project", required=True)
    run.add_argument("--modes", required=True, help="逗号分隔，如 full_narration,cross_narration")
    run.add_argument("--k", type=int, default=3)
    run.add_argument("--out", required=True, help="产物目录（angles.json / retells.json）")
    run.add_argument("--angles", default=None, help="冻结角度文件；缺省用 <out>/angles.json")
    run.add_argument("--judges", type=int, default=2, help="复述裁判数（1=单裁，2=双裁）")
    run.add_argument("--judge2-temp", type=float, default=0.3, help="第二裁温度")
    run.set_defaults(func=_cmd_run)
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
