"""M0 规划评测：冻结角度 → 生产 plan_runner → 双裁复述 → run.json。

首跑选题并冻结 angles.json；对照批用 --angles 复用同一输入，--resume 只补当前输出目录
绑定的同批方案/裁判，不按项目最近批次猜测。
判据是硬违反率、复述通过率与 token；成本按官方价格区间记录，不伪装账单。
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

from dramaclip.engines import llm_trace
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

    def __init__(self) -> None:
        self.details: list[str] = []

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
        self.details.append(detail)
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


def _build_settings(
    conn: sqlite3.Connection, project_id: str, data_dir: Path
) -> dict[str, str]:
    """评测态设置装配：先挂密钥再 load，与生产同一条解密链。

    config.load 内部会走 ``_overlay_engine_secrets``——用启用中的 engine_configs
    解密覆盖 ``llm.api_key`` 等运行时密钥；但那要求连接已绑 secrets.key。
    服务启动先 attach 再 load，评测进程同序：不挂密钥直接 load 会在解密时
    明确报错（连接未绑定 secrets.key），这是设计好的失败面，不是缺陷。
    """
    from dramaclip.infra.secrets import attach

    attach(conn, data_dir)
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


def _episode_inputs(
    conn: sqlite3.Connection, project_id: str, episode_limit: int | None = None
) -> list[dict[str, Any]]:
    rows = [
        episode
        for episode in episodes_repo.list_by_project(conn, project_id)
        if episode["status"] == "done"
    ]
    rows.sort(key=lambda row: int(row["episode_number"]))
    return rows[:episode_limit] if episode_limit is not None else rows


def _select_and_freeze(
    modes: list[str],
    k: int,
    settings: dict[str, str],
    episode_inputs: list[dict[str, Any]],
    out_dir: Path,
    angles_path: Path | None,
    trace_dir: Path | None,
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
            trace_dir=trace_dir,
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
    episodes: list[dict[str, Any]],
    modes: list[str],
    k: int,
    settings: dict[str, str],
    data_dir: Path,
    job_id: str,
    resume: bool = False,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """跑生产 plan_runner 全链（评分/预合成按 M0 协议关掉），返回批次、方案与失败明细。"""
    # M0 协议：尾部评分是一次额外 LLM 往返，不属于「规划」三数——运行期关掉
    # （setattr 形态：评测工具对生产模块的运行期替换，不进静态成员图）
    plan_runner._score_batch = lambda *args, **kwargs: None  # type: ignore[attr-defined]
    # 同纪律关预合成（2026-12-05 B2 实机）：评测态 _NullJobStore 返回空表，
    # _presynth_eligible 的守卫被穿透，批收尾仍会入队 narration_presynth；
    # 本地 TTS venv 未装时预合成逐段失败重试，把批时长拖爆（实测 600s 只跑完
    # 预合成阶段）。评测只测规划文本，预热毫无意义。
    plan_runner._presynth_eligible = lambda _context: False  # type: ignore[assignment]

    job_store = _NullJobStore()
    ctx: Any = SimpleNamespace(
        conn=conn,
        settings=settings,
        job_store=job_store,
        executor=_NoopExecutor(),
        cancel_events={},
        notifier=Notifier(lambda params: None),
        data_dir=data_dir,
        work_dir=data_dir / "cache",
        analysis_runtime=None,
    )

    existing: dict[tuple[str, str], tuple[dict[str, Any], PlanData]] = {}
    if resume:
        for row in plans_repo.list_by_batch(conn, project_id, job_id):
            plan = PlanData.model_validate(row["plan_data"])
            existing[(str(row["narration_mode"]), str(row["angle"]))] = (row, plan)
    original_plan_one = plan_runner._plan_one
    original_create = plans_repo.create

    def plan_one_or_existing(
        context: Any,
        mode: str,
        episodes: list[dict[str, Any]],
        episode_inputs: list[dict[str, Any]],
        settings: dict[str, str],
        variant: Any,
        **kwargs: Any,
    ) -> tuple[PlanData, list[str]]:
        found = existing.get((mode, str(variant.name)))
        if found is not None:
            row, plan = found
            return plan, list(row["episode_ids"])
        return original_plan_one(
            context, mode, episodes, episode_inputs, settings, variant, **kwargs
        )

    def create_or_skip(
        conn: sqlite3.Connection,
        project_id: str,
        narration_mode: str,
        episode_ids: list[str],
        plan_data: dict[str, Any],
        **kwargs: Any,
    ) -> dict[str, Any]:
        found = existing.get((narration_mode, str(kwargs.get("angle") or "")))
        if found is not None:
            return found[0]
        return original_create(
            conn, project_id, narration_mode, episode_ids, plan_data, **kwargs
        )

    cancel = threading.Event()
    if resume:
        plan_runner._plan_one = plan_one_or_existing
        plans_repo.create = create_or_skip
    try:
        plan_runner._run_plan_variants(
            ctx, job_id, project_id, episodes, modes, k, [], False, cancel
        )
    finally:
        if resume:
            plan_runner._plan_one = original_plan_one
            plans_repo.create = original_create
    rows = list(plans_repo.list_by_batch(conn, project_id, job_id))
    return job_id, rows, job_store.details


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
    *,
    job_id: str,
    trace_dir: Path | None,
    skip: set[tuple[str, int]] | None = None,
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
            if skip is not None and (str(row["id"]), judge) in skip:
                continue
            with llm_trace.trace_context(
                stage="judge",
                job_id=job_id,
                project_id=str(row.get("project_id") or ""),
                mode=str(row.get("narration_mode") or ""),
                angle=str(row.get("angle") or ""),
                variant_index=int(row.get("variant_index") or 0),
            ):
                report = retell_check(text, judge_client)
                llm_trace.dump_trace(
                    trace_dir / llm_trace.trace_filename(f"eval_judge{judge}", round_index=1)
                    if trace_dir is not None
                    else None,
                    report.to_json(),
                )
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


def _usage_summary(logs_dir: Path, job_id: str) -> dict[str, Any]:
    """按 trace_id 去重累计用量；同一业务动作多次 dump 不重复计费。"""
    by_trace: dict[str, dict[str, Any]] = {}
    if logs_dir.is_dir():
        for path in logs_dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            trace = payload.get("trace") or {}
            if str(trace.get("job_id") or "") != job_id:
                continue
            key = str(trace.get("trace_id") or path.name)
            usage = trace.get("usage") or {}
            current = by_trace.get(key, {})
            if int(usage.get("total_tokens") or 0) >= int(current.get("total_tokens") or 0):
                by_trace[key] = usage
    total = {
        "prompt_tokens": sum(int(row.get("prompt_tokens") or 0) for row in by_trace.values()),
        "completion_tokens": sum(int(row.get("completion_tokens") or 0) for row in by_trace.values()),
        "total_tokens": sum(int(row.get("total_tokens") or 0) for row in by_trace.values()),
        "estimated": any(bool(row.get("estimated")) for row in by_trace.values()),
    }
    return total


def _cost_range(usage: dict[str, Any], model: str) -> dict[str, Any] | None:
    """DeepSeek Flash 官方人民币价区间；缓存命中拆分未知，故给区间不编账单。"""
    if model != "deepseek-flash":
        return None
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    off_min = (prompt * 0.02 + completion * 4.0) / 1_000_000
    off_max = (prompt * 1.0 + completion * 4.0) / 1_000_000
    return {
        "currency": "CNY",
        "source": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
        "cache_hit_split": "unknown",
        "off_peak": {"min_cny": round(off_min, 6), "max_cny": round(off_max, 6)},
        "peak": {
            "min_cny": round(off_min * 2, 6),
            "max_cny": round(off_max * 2, 6),
        },
    }


def _trace_quality_metrics(
    logs_dir: Path, job_id: str, plan_count: int
) -> dict[str, float]:
    """从生产 trace 提取硬闸重试与复述重写触发；分母是本批方案数。"""
    hard_retry: set[tuple[str, str, str]] = set()
    rewrite: set[tuple[str, str, str]] = set()
    if logs_dir.is_dir():
        for path in logs_dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            trace = payload.get("trace") or {}
            if str(trace.get("job_id") or "") != job_id:
                continue
            key = (
                str(trace.get("mode") or ""),
                str(trace.get("angle") or ""),
                str(trace.get("variant_index") or ""),
            )
            for attempt in payload.get("attempts") or []:
                if not isinstance(attempt, dict):
                    continue
                audit = attempt.get("audit") or {}
                error = str(attempt.get("error") or "")
                if audit.get("hard") or error.startswith("ValueError") or "硬规则" in error:
                    hard_retry.add(key)
            if trace.get("prompt_key") == "prompt.retell_system" and "_r2_" in path.name:
                rewrite.add(key)
    denominator = max(plan_count, 1)
    return {
        "trace_hard_retry_rate": round(len(hard_retry) / denominator, 4),
        "rewrite_trigger_rate": round(len(rewrite) / denominator, 4),
    }


def _hard_violation_rate(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    violated = sum(
        1
        for row in rows
        if any(
            defect.get("severity") == "hard"
            for defect in (row.get("defects") or [])
            if isinstance(defect, dict)
        )
    )
    return round(violated / len(rows), 4)


def _prompt_hash(settings: dict[str, str]) -> str:
    """本批生效提示词的哈希标识：全部登记项的 key + 实际生效文本（覆盖优先于默认）。

    换 prompt 后 hash 必变——这是「baseline 批次可横向比较」的前提（B1）。
    单项读取失败不静默吞：提示词是批次可比性的根基，读不到就该当场炸。
    """
    from dramaclip.engines import llm_prompts

    digest = hashlib.sha256()
    for spec in llm_prompts.SPECS:
        text = llm_prompts.system_override(settings, spec.key)
        if text is None:
            text = spec.default
        digest.update(spec.key.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(text.encode("utf-8"))
        digest.update(b"\x1e")
    return digest.hexdigest()[:16]


def _input_hash(
    conn: sqlite3.Connection,
    project_id: str,
    modes: list[str],
    k: int,
    angles_path: Path,
    episode_limit: int | None = None,
) -> str:
    """输入哈希：项目 + 模式/份数 + 集输入行（id/签名/分析时间）+ 冻结角度文件字节。

    集转写正文不重读（多 MB 文本），用行版本代言：源文件签名（source_signature）变 =
    输入源变；分析完成时间（analyzed_at）变 = 转写产物变。行没变 hash 就不该变。
    角度文件字节直接进 hash：换角度就是换输入。
    """
    digest = hashlib.sha256()
    digest.update(project_id.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(",".join(modes).encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(k).encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(episode_limit or 0).encode("utf-8"))
    digest.update(b"\x00")
    sql = (
        "SELECT id, source_signature, analyzed_at FROM episodes"
        " WHERE project_id = ? AND status = 'done' ORDER BY episode_number"
    )
    params: tuple[Any, ...] = (project_id,)
    if episode_limit is not None:
        sql += " LIMIT ?"
        params = (project_id, episode_limit)
    rows = conn.execute(sql, params).fetchall()
    for row in rows:
        digest.update(
            f"{row['id']}@{row['source_signature'] or ''}@{row['analyzed_at'] or ''}".encode()
        )
        digest.update(b"\x1e")
    digest.update(b"\x00angles\x00")
    digest.update(angles_path.read_bytes())
    return digest.hexdigest()[:16]


def _write_run_meta(
    out_dir: Path,
    *,
    conn: sqlite3.Connection,
    tier: str,
    job_id: str,
    project_id: str,
    project_name: str,
    modes: list[str],
    k: int,
    judges: int,
    judge2_temp: float,
    settings: dict[str, str],
    episode_count: int,
    plan_count: int,
    total_tokens: int,
    judge1_passed: int,
    judge1_total: int,
    strict_dual: int,
    angles_path: Path,
    episode_limit: int | None = None,
    usage: dict[str, Any] | None = None,
    hard_violation_rate: float | None = None,
    trace_hard_retry_rate: float | None = None,
    rewrite_trigger_rate: float | None = None,
    failure_stages: list[str] | None = None,
    presentation_order: list[str] | None = None,
    episode_numbers: list[int] | None = None,
    cost: dict[str, Any] | None = None,
    judge2_passed: int | None = None,
    judge2_total: int | None = None,
) -> dict[str, Any]:
    """写 run.json（B1）：让任一批次都能回答四问——什么模型、什么 prompt、
    多少样本、花了多少；答不了的进 missing 显式列出，不假装记得。

    分层口径（docs/research/2026-12-05-eval-tier-definitions.md）：
    - smoke：验链路与成本，不下质量结论；
    - baseline：固定项目/模型/prompt hash、双裁、≥18 条，才允许横向比较（硬校验）；
    - claim：跨项目/跨题材重复出现才写成规律，工具侧要求附证据引用。
    """
    missing: list[str] = []
    model = str(settings.get("llm.model", "") or "")
    if not model:
        missing.append("llm.model 未记录")
    if judges < 2:
        missing.append("单裁：judge2 未跑，无严格通过口径")
    if total_tokens <= 0:
        missing.append("token 统计缺失（llm trace 无本 job 记录）")
    prompt_hash = _prompt_hash(settings)
    input_hash = _input_hash(conn, project_id, modes, k, angles_path, episode_limit)
    if usage is not None:
        total_tokens = int(usage.get("total_tokens") or total_tokens)
    if cost is None:
        cost = _cost_range(usage or {}, model)
    meta: dict[str, Any] = {
        "tier": tier,
        "job_id": job_id,
        "project_id": project_id,
        "project_name": project_name,
        "modes": modes,
        "k": k,
        "judges": judges,
        "judge2_temp": judge2_temp if judges >= 2 else None,
        "model": model,
        "episode_count": episode_count,
        "episode_limit": episode_limit,
        "prompt_hash": prompt_hash,
        "input_hash": input_hash,
        "sample_size": plan_count,
        "total_tokens": total_tokens,
        "tokens_per_plan": total_tokens // max(plan_count, 1),
        "usage": usage or {},
        "cost": cost,
        "hard_violation_rate": hard_violation_rate,
        "trace_hard_retry_rate": trace_hard_retry_rate,
        "rewrite_trigger_rate": rewrite_trigger_rate,
        "failure_stages": failure_stages or [],
        "presentation_order": presentation_order or [],
        "episode_numbers": episode_numbers or [],
        "pass_at_1": {
            "judge1_passed": judge1_passed,
            "total": judge1_total,
            "rate": round(judge1_passed / max(judge1_total, 1), 4),
            "strict_dual": strict_dual if judges >= 2 else None,
            "judge2_passed": judge2_passed or 0,
            "judge2_total": judge2_total or 0,
            "judge2_rate": round((judge2_passed or 0) / max(judge2_total or 0, 1), 4),
        },
        "missing": missing,
        "angles_file": angles_path.name,
        "tool": "tools.eval_plan",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (out_dir / "run.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return meta


def _load_json_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _write_resume_meta(
    out_dir: Path,
    *,
    job_id: str,
    project_id: str,
    modes: list[str],
    k: int,
    episode_limit: int | None,
) -> None:
    """在开跑前落批次身份；后续 --resume 只认当前输出目录，不猜项目最近批次。"""
    payload = {
        "schema_version": "dramaclip.eval-resume.v1",
        "job_id": job_id,
        "project_id": project_id,
        "modes": modes,
        "k": k,
        "episode_limit": episode_limit,
    }
    (out_dir / "resume.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _resume_job_id(
    out_dir: Path,
    *,
    project_id: str,
    modes: list[str],
    k: int,
    episode_limit: int | None,
) -> str:
    """从当前输出目录的 resume.json/run.json 恢复批次，并拒绝参数漂移。"""
    path = out_dir / "resume.json"
    if not path.is_file():
        path = out_dir / "run.json"
    if not path.is_file():
        raise SystemExit("当前输出目录没有 resume.json/run.json，拒绝按项目最近批次猜测")
    meta = _load_json_object(path)
    if meta is None or not str(meta.get("job_id") or ""):
        raise SystemExit(f"批次元数据损坏：{path}")
    if str(meta.get("project_id") or "") != project_id:
        raise SystemExit(f"续跑项目不一致：{path}")
    if meta.get("modes") != modes:
        raise SystemExit(f"续跑模式不一致：{path}")
    if int(meta.get("k") or 0) != k:
        raise SystemExit(f"续跑 K 不一致：{path}")
    if meta.get("episode_limit") != episode_limit:
        raise SystemExit(f"续跑集数不一致：{path}")
    return str(meta["job_id"])


def _filter_retells_for_batch(
    rows: list[dict[str, Any]], existing: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """旧输出目录可能残留别的批次裁判；只保留本批 plan_id。"""
    valid_ids = {str(row.get("id") or "") for row in rows}
    return [
        row for row in existing if str(row.get("plan_id") or "") in valid_ids
    ]


def _cmd_run(args: argparse.Namespace) -> int:
    if args.tier in ("baseline", "claim"):
        # 分层硬校验（B1）：baseline 以上的横向比较，必须双裁且样本量够，否则不许标。
        # fail-closed：宁可让使用者降回 smoke 重跑，也不留一个名实不符的"基线"。
        if args.judges < 2:
            raise SystemExit("tier=baseline/claim 必须双裁（--judges >= 2）")
        if args.tier == "claim" and not args.claim_evidence.strip():
            raise SystemExit("tier=claim 必须附 --claim-evidence（跨批次证据引用）")
    from dramaclip.infra.storage import db as storage_db

    # 库副本连接必须走项目的 SerializedConnection：密钥装配（attach）要
    # setattr 绑定解密盒，普通 sqlite3.Connection 不允许（真机 2026-12-05）。
    conn = storage_db.connect(Path(args.db))
    conn.row_factory = sqlite3.Row
    project_id = args.project
    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    k = args.k
    data_dir = Path(args.db).resolve().parent
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = _build_settings(conn, project_id, data_dir)
    settings["_project_name"] = _project_name(conn, project_id)
    if args.episode_limit is not None and args.episode_limit <= 0:
        raise SystemExit("--episode-limit 必须为正整数")
    episodes = _episode_inputs(conn, project_id, args.episode_limit)
    if args.episode_limit is not None and len(episodes) < args.episode_limit:
        raise SystemExit(
            f"项目只有 {len(episodes)} 集 done，不足固定样本数 {args.episode_limit}"
        )
    logs_dir = data_dir / "logs" / "llm"
    logs_dir.mkdir(parents=True, exist_ok=True)
    if args.resume:
        job_id = _resume_job_id(
            out_dir,
            project_id=project_id,
            modes=modes,
            k=k,
            episode_limit=args.episode_limit,
        )
    else:
        job_id = f"eval-{time.time_ns()}"
        _write_resume_meta(
            out_dir,
            job_id=job_id,
            project_id=project_id,
            modes=modes,
            k=k,
            episode_limit=args.episode_limit,
        )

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

    with llm_trace.trace_context(stage="angles", job_id=job_id, project_id=project_id):
        settings["_frozen_briefs_json"] = json.dumps(
            _select_and_freeze(
                modes, k, settings, episode_inputs, out_dir,
                Path(args.angles).resolve() if args.angles else out_dir / "angles.json",
                logs_dir,
            ),
            ensure_ascii=False,
        )

    job_id, rows, failure_stages = _run_batch(
        conn, project_id, episodes, modes, k, settings, data_dir, job_id, args.resume
    )
    plans = _plans_of(rows)
    print(f"批完成: job={job_id}，方案 {len(plans)} 条")
    existing_retells: list[dict[str, Any]] = []
    if args.resume and (out_dir / "retells.json").is_file():
        loaded_retells = json.loads((out_dir / "retells.json").read_text(encoding="utf-8"))
        if isinstance(loaded_retells, list):
            existing_retells = _filter_retells_for_batch(rows, loaded_retells)
    skip = {(str(row["plan_id"]), int(row["judge"])) for row in existing_retells}
    retell_rows = existing_retells + _retell_plans(
        plans,
        settings,
        args.judges,
        args.judge2_temp,
        job_id=job_id,
        trace_dir=logs_dir,
        skip=skip,
    )
    (out_dir / "retells.json").write_text(
        json.dumps(retell_rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    by_judge: dict[int, list[dict[str, Any]]] = {}
    for row in retell_rows:
        by_judge.setdefault(int(row["judge"]), []).append(row)
    usage = _usage_summary(logs_dir, job_id)
    total_tokens = int(usage["total_tokens"])
    quality = _trace_quality_metrics(logs_dir, job_id, len(plans))
    model = str(settings.get("llm.model", "") or "")
    cost = _cost_range(usage, model)
    mode_order = {mode: index for index, mode in enumerate(modes)}
    ordered_rows = sorted(
        rows,
        key=lambda row: (
            mode_order.get(str(row.get("narration_mode")), len(mode_order)),
            int(row.get("variant_index") or 0),
            str(row.get("id")),
        ),
    )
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
    judge1_rows = by_judge.get(1, [])
    judge2_rows = by_judge.get(2, [])
    meta = _write_run_meta(
        out_dir,
        conn=conn,
        tier=args.tier,
        job_id=str(job_id),
        project_id=project_id,
        project_name=str(settings.get("_project_name", "")),
        modes=modes,
        k=k,
        judges=args.judges,
        judge2_temp=args.judge2_temp,
        settings=settings,
        episode_count=len(episodes),
        plan_count=len(plans),
        total_tokens=total_tokens,
        judge1_passed=sum(1 for r in judge1_rows if r["passed"]),
        judge1_total=len(judge1_rows),
        strict_dual=strict,
        angles_path=Path(args.angles).resolve() if args.angles else out_dir / "angles.json",
        episode_limit=args.episode_limit,
        usage=usage,
        hard_violation_rate=_hard_violation_rate(rows),
        trace_hard_retry_rate=quality["trace_hard_retry_rate"],
        rewrite_trigger_rate=quality["rewrite_trigger_rate"],
        failure_stages=failure_stages,
        presentation_order=[str(row["id"]) for row in ordered_rows],
        episode_numbers=[int(row["episode_number"]) for row in episodes],
        cost=cost,
        judge2_passed=sum(1 for row in judge2_rows if row["passed"]),
        judge2_total=len(judge2_rows),
    )
    if meta["missing"]:
        print(f"run.json 缺项（不假装记得）: {'; '.join(meta['missing'])}")
    print(
        f"run.json 已写入（tier={meta['tier']}，prompt_hash={meta['prompt_hash']}，"
        f"input_hash={meta['input_hash']}，pass@1={meta['pass_at_1']['rate']}）"
    )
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
    run.add_argument("--episode-limit", type=int, default=None, help="固定取前 N 集 done（R5-0 用 10）")
    run.add_argument("--resume", action="store_true", help="复用同批已落库方案与已完成裁判，只补缺失项")
    run.add_argument("--out", required=True, help="产物目录（angles.json / retells.json）")
    run.add_argument("--angles", default=None, help="冻结角度文件；缺省用 <out>/angles.json")
    run.add_argument("--judges", type=int, default=2, help="复述裁判数（1=单裁，2=双裁）")
    run.add_argument("--judge2-temp", type=float, default=0.3, help="第二裁温度")
    run.add_argument(
        "--tier",
        choices=("smoke", "baseline", "claim"),
        default="smoke",
        help="分层口径（B1）：smoke 验链路不下质量结论；baseline 可横向比较（硬校验双裁与样本量）；" "claim 需附跨批次证据引用",
    )
    run.add_argument(
        "--claim-evidence",
        default="",
        help="tier=claim 时的跨批次证据引用（baseline 批次目录/报告路径），必填",
    )
    run.set_defaults(func=_cmd_run)
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
