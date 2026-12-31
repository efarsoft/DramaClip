"""规划执行体：逐模式取 K 条意图 → 逐条成稿落库 → 尾部评分。

自 api/narration_plans.py 逐字下沉（2026-11-26 工程债 ② 收尾批，语义零变化）：
job 池里真正跑的规划主流程。`_effective_settings`（全局默认 + 项目级覆盖）随
执行体走——执行开始与 RPC 受理期读的是同一份装配，只有一个定义点。
"""

from __future__ import annotations

import contextlib
import json
import threading
from dataclasses import dataclass
from typing import Any

from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines import llm_trace
from dramaclip.engines.narration import (
    copywriter,
    diversity,
    increment,
    mode_meta,
    mode_templates,
    overlap,
    performance_hint,
    quality_gate,
    raw_variants,
    script_driver,
    scriptwriter,
    story_arc,
    style_seed,
)
from dramaclip.engines.narration import pipeline as narration_pipeline
from dramaclip.engines.narration import (
    promo_task as promo_task_rules,
)
from dramaclip.engines.narration import styles as styles_lib
from dramaclip.engines.narration.conversion import grade
from dramaclip.engines.narration.mode_vocab import policy_of, task_scoped
from dramaclip.engines.narration.models import PlanData, RawClipOptions
from dramaclip.flows import draft_race
from dramaclip.flows.job_errors import is_fatal_job_error
from dramaclip.flows.job_runner import launch_threaded_job
from dramaclip.flows.narration import (
    _angle_variants,
    _binge_variants,
    _casting_for,
    _collect_prior_texts,
    _deterministic_variants,
    _finalize_scripted_retell,
    _inject_run_settings,
    _reject_same_episode_sibling,
    _rewrite_copy_until_retellable,
    _score_batch,
    _settle_failed,
    _slot_label,
    _Variant,
    _worst_overlap,
    line_signature,
)
from dramaclip.flows.narration_inputs import speaker_mapping_of as _speaker_mapping_of
from dramaclip.infra import config
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo

#: 每条方案之间的间隔（秒）。2026-09-15 与 429 退避同批引入，防「九模式连发选题」
#: 触发 QPS 上限。单列成常量是为了测试能打桩——规划用例不必各睡几轮 3 秒
#: （2026-11-26 实测占全量套件近四成）；等待可被取消打断。
_VARIANT_GAP_S = 3.0

#: 非致命连续失败达到该条数时警告一次（不中断批处理）；停批只留给致命错误。
_CONTINUE_WARN_AFTER = 3


def _effective_settings(context: AppContext, project_id: str) -> dict[str, str]:
    """全局默认 + 项目级覆盖（规格 §4.3 的「默认 + 覆盖」）。
    """
    settings = dict(context.settings)
    for key, value in projects_repo.get_settings(context.conn, project_id).items():
        if value is not None:
            settings[str(key)] = (
                value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            )
    return settings


# 渲染类前台作业：预合成不与导出/成片自检抢 TTS worker、ffmpeg 与显存。
_FRONT_BUSY_TYPES = frozenset({"export", "export_selfcheck"})


def _front_busy(context: AppContext) -> bool:
    """渲染类前台作业是否在跑（入队守卫与逐段让位共用同一判据）。"""
    types = {row.get("type") for row in context.job_store.list_recent(active_only=True)}
    return bool(types & _FRONT_BUSY_TYPES)


def _presynth_auto(settings: dict[str, str]) -> bool:
    """规划收官后是否自动预合成配音（`narration.presynth_auto`，默认关）。

    默认关（2026-12-10 业主裁决「方案还没确认就自动跑配音不合适」）：预热的是本批
    全部方案，用户多半只挑一条、还可能改稿/重掷/精修（缓存键随文案变），大半白烧，
    且占着 GPU。开关只挡**自动**入队；出片照常真合成，预热能力本身没动。

    真值集走 `config.get_bool`（{"1","true","on","yes"}）：设置页开关写的是
    "true"/"false"，只认 "1" 会让界面上打开的开关实际不生效。
    """
    return config.get_bool(settings, "narration.presynth_auto")


def _presynth_eligible(context: AppContext) -> bool:
    """预合成入队守卫：没有渲染类前台作业在跑、也没有同类预合成在跑。"""
    types = {row.get("type") for row in context.job_store.list_recent(active_only=True)}
    return not _front_busy(context) and "narration_presynth" not in types


def _presynth_work(
    context: AppContext,
    job_id: str,
    plans: list[PlanData],
    settings: dict[str, str],
    cancel_event: threading.Event,
) -> str | None:
    """narration_presynth 作业体：逐方案预热配音缓存，进度上账面。

    与导出同一路径、同一 work_dir（`context.work_dir / "tts"`），产物与缓存键
    完全一致，出片阶段真引擎零调用。预热失败只在日志留痕不拦批（语义见
    `presynthesize_plan_audio`）；取消在方案间生效，已备好的段保留。
    `pause_when` 逐段让位：入队守卫只挡得住入队瞬间，导出可能在预热中途发起
    （本地克隆系单 worker 进程，不让位就把导出关键路径逐段往后顶）。
    """
    slots = sum(len(plan.narration_texts) for plan in plans)
    if slots == 0:
        return None  # 纯台词剪辑批（无旁白）没有可预热的，静默收官
    warmed = 0
    for plan in plans:
        got, _total = narration_pipeline.presynthesize_plan_audio(
            plan,
            settings,
            context.work_dir / "tts",
            context.data_dir / "models",
            data_dir=context.data_dir,
            log=context.notifier.log,
            cancel=cancel_event,
            pause_when=lambda: _front_busy(context),
        )
        warmed += got
        context.job_store.set_progress(job_id, round(warmed / slots * 100, 1), "预合成配音")
        if cancel_event.is_set():
            context.job_store.mark_cancelled(job_id)
            return None
        if _front_busy(context):
            return (
                f"后台预合成为导出让路: {warmed}/{slots} 段已备"
                "（其余出片时照常真合成，导出完可重新规划再预热）"
            )
    if warmed < slots:
        return f"后台预合成部分完成: {warmed}/{slots} 段就绪（失败段出片时照常真合成）"
    return f"后台预合成完成: {warmed} 段配音已备好，出片直接用"


def _settle_plan_batch(
    context: AppContext,
    job_id: str,
    project_id: str,
    settings: dict[str, str],
    presynth_candidates: list[PlanData],
    cancel_event: threading.Event,
    failures: list[str],
) -> None:
    """批收尾三件事按既定次序：终态落账 → 尾部评分 → 预合成入队。

    B10：评分在 job 落终态**之后**跑——job 的成败与时长只由方案生成决定，评分
    慢/炸都不影响已定的终态（业主红线：评分失败不挡方案生成）；取消的作业不评分。
    C1：规划干净收官（无失败、无取消）且批内有落库方案、且 `narration.presynth_auto`
    开着时，入队 narration_presynth 把配音缓存先热好——出片的 TTS 是耗时大头。**默认
    关**（2026-12-10 业主裁决）：方案还没经用户确认就开跑配音不合适，预热的是本批
    全部方案且改稿即失效。守卫：渲染类作业在跑不抢资源；已有预合成在跑不重复入队；
    纯台词批（无旁白）进作业体后静默空转；预热失败不反咬规划。
    """
    if cancel_event.is_set():
        context.job_store.mark_cancelled(job_id)
    elif failures:
        detail = "; ".join(failures)
        context.job_store.mark_failed(job_id, detail)
        context.notifier.log("error", f"部分方案失败: {detail}")
    else:
        context.job_store.set_progress(job_id, 100.0)
        context.job_store.mark_completed(job_id)
    if not cancel_event.is_set():
        _score_batch(context, job_id, project_id, settings)
        if (
            not failures
            and presynth_candidates
            and _presynth_auto(settings)
            and _presynth_eligible(context)
        ):
            launch_threaded_job(
                context,
                job_type="narration_presynth",
                ref_id=project_id,
                work=lambda _jid, _cancel: _presynth_work(
                    context, _jid, presynth_candidates, settings, _cancel
                ),
                failure_message=lambda exc: f"后台预合成失败: {exc}",
                thread_prefix="presynth",
            )


#: 跨批故事线软避重回看的批次数：最近 N 批生成过的线，新批次尽量换一条。
_STORY_HISTORY_BATCHES = 5


@dataclass(frozen=True)
class _LineHistory:
    """跨批故事线去重账（2026-12-23）：已导出=硬避（不得再出），最近 N 批=软避（尽量换）。"""

    hard_names: frozenset[str] = frozenset()
    hard_sigs: frozenset[str] = frozenset()
    soft_names: tuple[str, ...] = ()
    soft_sigs: frozenset[str] = frozenset()

    def is_hard(self, variant: _Variant) -> bool:
        sig = line_signature(variant.storyline)
        return variant.name in self.hard_names or (bool(sig) and sig in self.hard_sigs)

    def is_soft(self, variant: _Variant) -> bool:
        sig = line_signature(variant.storyline)
        return variant.name in self.soft_names or (bool(sig) and sig in self.soft_sigs)


def _is_zero_copy_card(card: str, context: AppContext) -> bool:
    """方案行/卡片 id 是否零文案模板：先归一基础模式，再读 ModePolicy.tts。"""
    settings = getattr(context, "settings", None) or {}
    try:
        base = mode_templates.resolve(card, settings).base
    except Exception:  # noqa: BLE001 - 坏行/未知卡只当不是零文案
        base = card
    try:
        return not policy_of(base).tts
    except KeyError:
        return False


def _line_history(context: AppContext, project_id: str) -> _LineHistory:
    """汇总项目既往纯原片方案的故事线账。

    - 硬避：已导出成片（export_jobs 里有 completed 行引用该方案）的角度名与线签名；
    - 软避：最近 `_STORY_HISTORY_BATCHES` 批生成过（未导出）的角度名与线签名。
    签名来自 plan_data.storyline（拍点/爆点/结尾引文归一哈希）；旧库行没有 story
    line 时退化为只按角度名比对。读库失败由调用方兜住（不挡规划）。
    """
    rows = [
        row
        for row in plans_repo.list_by_project(context.conn, project_id)
        if _is_zero_copy_card(str(row.get("narration_mode") or ""), context)
    ]
    if not rows:
        return _LineHistory()
    exported: set[str] = set()
    with contextlib.suppress(Exception):
        for job in exports_repo.list_by_project(context.conn, project_id):
            if str(job.get("status") or "") == "completed" and job.get("narration_plan_id"):
                exported.add(str(job["narration_plan_id"]))
    ordered = sorted(rows, key=lambda row: int(row.get("created_at") or 0), reverse=True)
    recent_batches: list[str] = []
    for row in ordered:
        key = str(row.get("batch_id") or row.get("id") or "")
        if key and key not in recent_batches:
            recent_batches.append(key)
        if len(recent_batches) >= _STORY_HISTORY_BATCHES:
            break
    recent = set(recent_batches)
    hard_names: set[str] = set()
    hard_sigs: set[str] = set()
    soft_names: list[str] = []
    soft_sigs: set[str] = set()
    for row in ordered:
        name = str(row.get("angle") or "").strip()
        sig = ""
        data = row.get("plan_data")
        if isinstance(data, dict):
            try:
                parsed = PlanData.model_validate(data)
                sig = line_signature(parsed.storyline)
            except Exception:  # noqa: BLE001 - 单条坏行不影响历史账
                sig = ""
        if str(row.get("id") or "") in exported:
            if name:
                hard_names.add(name)
            if sig:
                hard_sigs.add(sig)
            continue
        batch_key = str(row.get("batch_id") or row.get("id") or "")
        if batch_key in recent:
            if name and name not in soft_names:
                soft_names.append(name)
            if sig:
                soft_sigs.add(sig)
    return _LineHistory(
        hard_names=frozenset(hard_names),
        hard_sigs=frozenset(hard_sigs),
        soft_names=tuple(soft_names),
        soft_sigs=frozenset(soft_sigs),
    )


def _task_axis_for(mode: str, tasks: list[str]) -> list[str]:
    """该模式要吃哪些叙事目标：纯剪辑没有旁白，一个目标就够（不重复出片）。

    长剧情同办：它的变体轴是「换一段集」而不是「换一个叙事目标」，按目标各出一批
    只会把同一段集连放 K×目标数 遍——逐帧相同，纯属白烧 TTS。判据单源在
    mode_vocab.task_scoped（mode_meta 的卡片标记同源）。入参是**引擎身份**（基础
    模式）：变体的形态轴跟基础模式走。
    """
    return [""] if not task_scoped(mode) else tasks


def _unit_promo_and_raw(
    resolved: mode_templates.ResolvedMode, raw: RawClipOptions
) -> tuple[str, RawClipOptions]:
    """模板卡的默认交付形态与纯原片形态标记（M1b）：卡片 promo_tasks 作默认形态。"""
    promo = resolved.promo_tasks[0] if resolved.promo_tasks else ""
    flavor = raw_variants.flavor_of(resolved.params, resolved.promo_tasks)
    if not policy_of(resolved.base).tts and flavor:
        raw = raw.model_copy(update={"variant_flavor": flavor})
    return promo, raw


def _traced_angle_variants(
    context: AppContext,
    resolved: mode_templates.ResolvedMode,
    label: str,
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
    k: int,
    excluded_angles: list[str],
    job_id: str,
    project_id: str,
    promo_task: str = "",
    recent_angles: list[str] | None = None,
    candidate_storylines: list[dict[str, Any]] | None = None,
) -> list[_Variant]:
    """一次选题往返包进 plan 业务头：角度 token 归到本批 job/卡片，不留无主账。

    选题只认引擎身份（``resolved.base``，C 批变体归一到基础模式）；归账用卡片 id。
    """
    mode = resolved.base
    policy = policy_of(mode)
    with llm_trace.trace_context(
        stage="plan", job_id=job_id, project_id=project_id, mode=resolved.mode,
        angle="", variant_index=0,
    ):
        if policy.variant_axis == "windows":
            # 确定性编排，变体轴只有「换一段集」：不跑选题模型，也就不会烧 token
            return _binge_variants(
                context, label, episode_inputs, k, excluded_angles, settings, candidate_storylines
            )
        if policy.variant_axis == "storyline":
            try:
                return _angle_variants(
                    context, mode, label, episode_inputs, settings, k, excluded_angles,
                    zero_copy=True, promo_task=promo_task, recent_angles=recent_angles,
                    candidate_storylines=candidate_storylines,
                )
            except Exception as exc:  # noqa: BLE001 - 选线失败回落确定性故事线
                context.notifier.log(
                    "warning", f"{label} 跨集选线失败，回落确定性故事线：{str(exc)[:80]}"
                )
                return _deterministic_variants(
                    context, mode, label, episode_inputs, k, excluded_angles
                )
        return _angle_variants(
            context, mode, label, episode_inputs, settings, k, excluded_angles,
            promo_task=promo_task,
            recent_angles=recent_angles if policy.variant_axis == "storyline" else None,
        )


def _run_plan_variants(
    context: AppContext,
    job_id: str,
    project_id: str,
    episodes: list[dict[str, Any]],
    modes: list[str],
    k: int,
    excluded_angles: list[str],
    rerolled: bool,
    cancel_event: threading.Event,
    promo_tasks: list[str] | None = None,
    raw_options: dict[str, Any] | None = None,
    evidence_override: dict[str, str] | None = None,
) -> None:
    """逐模式取 K 条方案意图 → 逐条成稿落库（配音推迟到勾选出片）。

    一剧三版可多选：promo_tasks 里每个目标各出一批（每模式每目标 k 条），
    每条方案仍只带一个 promo_task，数据模型不变。

    ``evidence_override``：规划面板的本次证据口径覆盖（已在 API 层校验的
    narration.evidence_* 键），只并入本 job 的 settings 副本，不写全局/项目设置。
    """
    task_axis = list(promo_tasks or []) or [""]
    try:
        context.job_store.mark_running(job_id)
        settings = _effective_settings(context, project_id)
        if evidence_override:
            settings.update(evidence_override)
        if config.get_bool(settings, "narration.performance_hint"):
            # 回流建议（可选）：本剧历史中位完播最高的模式/母题，写成一行参考附到写稿
            # 提示词；只作参考不改判据。默认关；读不到不挡规划。
            try:
                settings["_performance_hint"] = performance_hint.prompt_line(
                    performance_hint.project_hint(
                        exports_repo.list_publish_entries(context.conn), project_id
                    )
                )
            except Exception as exc:  # noqa: BLE001 - 回流建议是增强，读不到不影响规划
                context.notifier.log("warning", f"回流建议读取失败，本次不注入: {exc}")
        engine = {mode: mode_templates.resolve(mode, settings) for mode in modes}  # 卡片→引擎
        speaker_mapping = _speaker_mapping_of(settings)
        try:
            settings["_prior_texts_json"] = json.dumps(
                _collect_prior_texts(context, project_id), ensure_ascii=False
            )
        except Exception as exc:  # noqa: BLE001 - 既往稿读不了＝跨稿查重退化为同稿内，不挡生成
            context.notifier.log("warning", f"同剧既往稿读取失败，跨稿查重退化为同稿内: {exc}")
        bases = [engine[mode].base for mode in modes]
        try:
            episode_inputs = _inject_run_settings(context, settings, episodes, bases)
        except Exception as exc:  # noqa: BLE001 - 任务级装配失败必须落进 jobs 表，不能留 running
            _settle_failed(context, job_id, str(exc))
            context.notifier.log("error", f"任务上下文装配失败: {exc}")
            return

        # 跨批故事线去重（2026-12-23）：已导出的线硬避（并进 excluded），最近几批生成过
        # 的线软避（写进选题提示词 + 结果排序把没撞的排在前面）。
        try:
            history = _line_history(context, project_id)
        except Exception as exc:  # noqa: BLE001 - 历史账读不了只退化为不去重
            context.notifier.log("warning", f"故事线历史读取失败，本次不做跨批去重: {exc}")
            history = _LineHistory()
        effective_excluded = list(excluded_angles)
        for name in history.hard_names:
            if name not in effective_excluded:
                effective_excluded.append(name)
        recent_angles = list(history.soft_names)
        # 项目故事线候选（分析批次收尾沉淀）：纯原片选线、长剧情先定弧都优先用候选池，
        # 候选被历史硬避排除或不够用时提示词允许新开线；读不到只当没有。
        candidate_storylines: list[dict[str, Any]] = []
        if any(
            policy_of(base).variant_axis in {"storyline", "windows"} for base in bases
        ):
            try:
                from dramaclip.flows import storyline_flow

                candidate_storylines = storyline_flow.ready_candidates(context, project_id)
            except Exception as exc:  # noqa: BLE001 - 候选读不了不挡规划
                context.notifier.log("warning", f"故事线候选读取失败，本次按现选线生成: {exc}")

        raw_generation = RawClipOptions.model_validate(raw_options or {})
        history_spans = None
        if any(not policy_of(base).tts for base in bases) and raw_generation.avoid_history:
            try:
                history_spans = _adopted_raw_spans(context, project_id)
            except Exception as exc:  # noqa: BLE001 - 历史读取失败只退化为不避重
                context.notifier.log("warning", f"历史取材窗口读取失败，本次不做窗口避重: {exc}")
        # 纯剪辑/字幕流没有旁白，「拉新/留存」对它不生效：只出 1 条，不按目标数重复出片
        axes = {mode: _task_axis_for(engine[mode].base, task_axis) for mode in modes}
        total = sum(len(axis) * k for axis in axes.values())
        done_count = 0
        failures: list[str] = []
        # 失败策略：鉴权/额度/磁盘类不可恢复错误第一条即停（重试没有意义）；
        # 其余单条失败照旧记账并继续剩余变体，连续失败到阈值只警告一次——
        # 候选内容问题与瞬时错误都不该拖垮整批，是否在持续失败时降速/减半
        # 待真实失败分布校准后再定。
        consecutive_failures = 0
        # C1 预合成的候选：本批成功落库的方案（失败/超重叠的不预热）。
        presynth_candidates: list[PlanData] = []
        # 模式×目标 展开成一维任务轴：每个 (模式,目标) 各摊 k 条；variant_index 在模式内
        # 连续编号（目标 2 从 k+1 起），队列骨架与失败行才对得上号
        units = [
            (mode, task, task_pos * k)
            for mode in modes
            for task_pos, task in enumerate(axes[mode])
        ]
        # 跨形态共享的已接受池（2026-12-23）：同一模式的投流切片/结尾钩子片/二创回顾
        # 共用一份 accepted——重叠率跨形态比，卡面标注（overlap_max）与兄弟重叠
        # 闸门都按「同一部剧出的所有片」口径，不再形态之间互相撞车。
        accepted_by_mode: dict[str, list[tuple[_Variant, PlanData]]] = {}
        for pos, (mode, task, index_base) in enumerate(units):
            if cancel_event.is_set():
                break
            zero_copy = not policy_of(engine[mode].base).tts
            label = mode_meta.merged_labels(settings).get(mode, mode)
            # 多目标批的标签带目标后缀，用户才分得清这条是拉新还是留存
            unit_promo, unit_raw = _unit_promo_and_raw(engine[mode], raw_generation)
            promo = task or unit_promo
            head = (
                label
                if len(axes[mode]) == 1
                else f"{label}·{promo_task_rules.LABELS[task]}"
            )
            # 批内已产文案做避重与闸门基准。
            past_copies: list[str] = []
            # 跨任务历史预填（W9·跨片避重）：批内三件套只看得到本批——追更场景
            # 「上次那条视频」的表达趋同它看不见。同项目近期成稿预填进基准；
            # 预取失败只少一层保护，不挡生成。
            with contextlib.suppress(Exception):
                past_copies.extend(_collect_prior_texts(context, project_id))
            try:
                variants = _traced_angle_variants(
                    context, engine[mode], label, episode_inputs, settings, k,
                    effective_excluded, job_id, project_id, promo_task=promo,
                    recent_angles=recent_angles, candidate_storylines=candidate_storylines,
                )
                if zero_copy and (history.soft_names or history.soft_sigs):
                    # 软避：撞了最近批次的线不判死，只把没撞的排到前面（st 稳定排序）。
                    variants = sorted(variants, key=lambda item: 1 if history.is_soft(item) else 0)
            except Exception as exc:  # noqa: BLE001 - 取意图失败 = 这个模式的 K 条全没了
                # 按 K 条记账：界面才不会把「这个模式一条都没出」显示成「这个模式本来就没有方案」
                for i in range(index_base + 1, index_base + k + 1):
                    line = f"{head}·第{i}条: {exc}"
                    failures.append(line)
                    context.job_store.append_detail(job_id, line)
                context.notifier.log("error", f"{head} 取方案意图失败: {exc}")
                done_count += k
                context.job_store.set_progress(
                    job_id, round(done_count / total * 100, 1), f"{head} 选题失败"
                )
                continue

            # 纯原片剪辑的多个交付形态共用一份已接受池（2026-12-23）：同一模式的投流
            # 切片/结尾钩子片/二创回顾都是「同一条线的不同剪法」，跨形态比重叠率
            # （卡面 overlap_max 标注 + 几乎同片的高重叠提示；同形态内按 60% 提示线）。
            # 含文案的解说模式仍按 (模式, 形态) 各自计池：它们的形态差在文案与结构。
            accepted: list[tuple[_Variant, PlanData]] = (
                accepted_by_mode.setdefault(mode, []) if zero_copy else []
            )
            for index, variant in enumerate(variants, start=index_base + 1):
                if cancel_event.is_set():
                    break
                tag = f"{head}·{_slot_label(variant, index)}"
                if variant.evidence_warnings:
                    # warn 证据档：方案继续生成，但把「证据待核」写进作业日志，
                    # 与卡片标记互为留痕（卡片读 PlanData.evidence_warnings）。
                    context.notifier.log(
                        "warning",
                        f"{tag} 证据待核：{'；'.join(variant.evidence_warnings)[:200]}",
                    )
                try:
                    if zero_copy and history.is_hard(variant):
                        raise ValueError(
                            f"故事线「{variant.name}」与已导出成片重复——跨批硬避，"
                            "这条角度不出；重新规划换一条线"
                        )
                    _reject_same_episode_sibling(engine[mode].base, variant, accepted)
                    # auto+母题配方：清任务级 _style_directives（题材静态映射的
                    # 节拍指令），让母题情绪配方独占文风——两套节拍永不同场；
                    # 人工显式选了风格则保留 directives、配方让位。
                    # 风格种子不随配方让位：它只管声口细节不碰节拍，配方场合
                    # 存活才有「同剧不同人」的差异化（该场合恰恰是 auto 大盘）。
                    suppress_directives = (
                        not styles_lib.is_manual_style(settings)
                        and bool(story_arc.card_of(variant.arc))
                    )
                    saved_directives = settings.get("_style_directives")
                    if suppress_directives:
                        settings["_style_directives"] = str(
                            settings.get("_style_seed_text") or ""
                        )
                    try:
                        with llm_trace.trace_context(
                            stage="plan", job_id=job_id, project_id=project_id,
                            mode=mode, angle=variant.name, variant_index=index,
                            style_seed=str(settings.get("_style_seed_id") or ""),
                        ):
                            # 多稿竞争：LLM 写稿链同角度产 N 稿择优（默认 1=现行为）；
                            # 规则编排是纯函数，同输入同输出，一稿即定稿。循环变量
                            # 用默认参绑定进构建闭包（B023），race 在本迭代内立即消费。
                            def _build(
                                _mode: str = mode,
                                _variant: _Variant = variant,
                                _past: list[str] | None = past_copies or None,
                                _accepted: list[tuple[_Variant, PlanData]] | None = accepted,
                                _promo: str = promo,
                                _raw: RawClipOptions | None = unit_raw,
                            ) -> PlanData:
                                return _plan_one(
                                    context, engine[_mode], episodes, episode_inputs, settings,
                                    _variant,
                                    past_copies=_past,
                                    speaker_mapping=speaker_mapping,
                                    accepted_plans=_accepted,
                                    promo_task=_promo,
                                    raw_options=_raw,
                                    history_spans=history_spans,
                                )[0]

                            plan, _picked = draft_race.race(
                                _build,
                                draft_race.drafts_per_variant(settings)
                                if draft_race.raceable(engine[mode].base)
                                else 1,
                                label=variant.name,
                                log=context.notifier.log, settings=settings,
                            )
                            used_ids = sorted(
                                {segment.episode_id for segment in plan.timeline}
                            )
                    finally:
                        if suppress_directives:
                            if saved_directives is None:
                                settings.pop("_style_directives", None)
                            else:
                                settings["_style_directives"] = saved_directives
                    worst = _worst_overlap(plan, accepted)
                    plans_repo.create(
                        context.conn,
                        project_id,
                        mode,
                        used_ids,
                        plan.model_dump(),
                        status=grade(plan),
                        angle=variant.name,
                        angle_reason=variant.reason,
                        variant_index=index,
                        overlap_max=None if worst is None else worst.ratio,
                        batch_id=job_id,
                        defects_json=_defects_json(plan),
                        increment_json=_increment_json(plan),
                    )
                    accepted.append((variant, plan))
                    presynth_candidates.append(plan)
                    past_copies.append(
                        "\n".join(item.text for item in plan.narration_texts)
                    )
                except Exception as exc:  # noqa: BLE001 - 单条方案失败不中断兄弟与其他模式
                    failures.append(f"{tag}: {exc}")
                    context.job_store.append_detail(job_id, failures[-1])
                    context.notifier.log("error", f"{tag} 方案失败: {exc}")
                    if is_fatal_job_error(exc):
                        context.notifier.log(
                            "error", "不可恢复错误（鉴权/额度/磁盘），规划停批——修复配置后重新规划"
                        )
                        raise
                    consecutive_failures += 1
                    if consecutive_failures == _CONTINUE_WARN_AFTER:
                        context.notifier.log(
                            "warning",
                            f"已连续 {consecutive_failures} 条方案失败，"
                            "按当前策略继续尝试剩余方案；若长时间无成功，请检查网络或模型配置",
                        )
                else:
                    consecutive_failures = 0
                done_count += 1
                context.job_store.set_progress(
                    job_id, round(done_count / total * 100, 1), tag
                )
                if pos < len(units) - 1:
                    # 变体间隔见 _VARIANT_GAP_S 注释：取消即醒；末条之后无下一条，不再等
                    cancel_event.wait(_VARIANT_GAP_S)

        _settle_plan_batch(
            context, job_id, project_id, settings,
            presynth_candidates, cancel_event, failures,
        )
    except Exception as exc:  # noqa: BLE001 - 逐变体守卫之外的抛出没人接就是一行永停 running
        reason = f"规划任务异常终止: {type(exc).__name__}: {exc}"
        # 落库之外必须上日志面板：只写 jobs 行的异常，用户在日志里翻不到痕迹
        context.notifier.log("error", reason)
        _settle_failed(context, job_id, reason)
    finally:
        context.cancel_events.pop(job_id, None)


def _defects_json(plan: PlanData) -> str | None:
    """方案缺陷快照的落库串：无缺陷存 NULL（老库/未跑审查同形），不存空数组。"""
    return json.dumps(plan.defects, ensure_ascii=False) if plan.defects else None


def _increment_json(plan: PlanData) -> str | None:
    return json.dumps(plan.increment, ensure_ascii=False) if plan.increment else None


#: 跨形态「几乎同一部片」闸门（纯原片共享池）。同形态兄弟仍按 overlap.OVERLAP_LIMIT
#: (60%) 拦；不同交付形态本就取材同一条线，只有剪出来几乎逐秒相同时才判重。
_CROSS_FORM_OVERLAP_LIMIT = 0.95


def _timeline_seq(plan: PlanData) -> list[tuple[str, float, float]]:
    return [(seg.episode_id, round(seg.start, 1), round(seg.end, 1)) for seg in plan.timeline]


def _warn_high_overlap(
    notifier: Any, plan: PlanData, accepted: list[tuple[_Variant, PlanData]]
) -> None:
    """高重叠只警告、不吞方案：继续生成落库，overlap_max 照标，由人取舍。

    跨形态换排/换窗不提示；仅同形态超线、或跨形态同窗同序逐秒相同才警告。
    """
    for index, (variant, other) in enumerate(accepted, start=1):
        ratio = overlap.overlap(plan, other)
        same_form = (plan.promo_task or "") == (other.promo_task or "")
        limit = overlap.OVERLAP_LIMIT if same_form else _CROSS_FORM_OVERLAP_LIMIT
        if ratio <= limit:
            continue
        if not same_form and _timeline_seq(plan) != _timeline_seq(other):
            continue
        note = "" if same_form else "（同一模式的另一交付形态剪出了逐秒相同的片）"
        notifier.log(
            "warning",
            f"取材与「{_slot_label(variant, index)}」重叠 {ratio:.0%}，"
            f"超过 {limit:.0%}{note}——已保留，可在方案卡查看重叠率后取舍",
        )


def _adopted_raw_spans(context: AppContext, project_id: str) -> overlap.Spans:
    """汇总既往可采用纯原片方案的取材窗，供新方案软避重。

    只认 ready：失败/审查未过的 draft 没有被用户采用，不应永久占用素材。导出不会
    改方案状态，已导出的 ready 方案自然包含在内。坏行跳过，不阻塞新规划。
    """
    merged: overlap.Spans = {}
    for row in plans_repo.list_by_project(context.conn, project_id):
        if row.get("status") != "ready" or not _is_zero_copy_card(
            str(row.get("narration_mode") or ""), context
        ):
            continue
        data = row.get("plan_data")
        if not isinstance(data, dict):
            continue
        try:
            previous = PlanData.model_validate(data)
        except Exception:  # noqa: BLE001 - 单条历史坏数据不影响本次生成
            continue
        merged = overlap.union_spans(merged, overlap.source_spans(previous))
    return merged


def _plan_one(
    context: AppContext,
    resolved: mode_templates.ResolvedMode,
    episodes: list[dict[str, Any]],
    episode_inputs: list[dict[str, Any]],
    settings: dict[str, str],
    variant: _Variant,
    *,
    past_copies: list[str] | None = None,
    speaker_mapping: dict[str, str] | None = None,
    accepted_plans: list[tuple[_Variant, PlanData]] | None = None,
    promo_task: str = "",
    raw_options: RawClipOptions | None = None,
    history_spans: overlap.Spans | None = None,
) -> tuple[PlanData, list[str]]:
    """按取材意图产出一条方案（未配音、未落库）。返回 (方案, **实际用到**的集 id)。

    ``resolved``：编排/自检认基础模式、文案自称用卡片名；变体的 brief 覆盖只在编排时叠上。
    """
    mode = resolved.base
    policy = policy_of(mode)
    trace_dir = llm_trace_dir(context)
    # 叙事任务只锁任务/素材范围/结尾类型，不携带秒数；空串=零文案/试跑未指定。
    angle_block = (
        variant.angle_block + promo_task_rules.block(promo_task)
        + increment.writing_context(settings, query=f"{variant.name} {variant.reason}")
    ) + script_driver.template_focus_block(resolved.briefs) + str(
        settings.get("_performance_hint") or ""
    )
    if policy.script_driven:
        wanted = set(variant.episode_numbers)
        scoped = [
            episode for episode in episode_inputs if int(episode["number"]) in wanted
        ]
        if not scoped:
            raise ValueError(f"角度「{variant.name}」的取材集都没有转写")
        context.notifier.log(
            "info",
            f"跨集输入：{len(scoped)} 集 → "
            f"{scriptwriter.transcript_view_summary(len(scoped))}",
        )
        plan, used_ids = script_driver.script_dialogue_plan(
            scoped,
            resolved.layer(settings),
            angle_block=angle_block,
            trace_dir=trace_dir,
            past_copies=past_copies,
        )
        meta = {
            "spine": variant.spine,
            "arc": variant.arc,
            "style_seed": style_seed.label_of(settings),
            "promo_task": promo_task,
            "evidence_warnings": list(variant.evidence_warnings),
            "template_id": resolved.template_id,
            "template_version": resolved.version,
            "template_policy": resolved.snapshot(),
        }
        plan = plan.model_copy(update=meta)
        _warn_high_overlap(context.notifier, plan, accepted_plans or [])
        plan = _finalize_scripted_retell(
            context, plan, scoped=scoped, settings=resolved.layer(settings),
            angle_block=angle_block, trace_dir=trace_dir, past_copies=past_copies, meta=meta,
        )
        used_ids = sorted({seg.episode_id for seg in plan.timeline})
        # 剧本驱动没有 material（时间轴自带台词窗），只按声明的取材集查越界。
        return quality_gate.finalize(plan, episodes=used_ids), used_ids
    scenes, highlights, material = _casting_for(
        context, episodes, variant, speaker_mapping=speaker_mapping
    )
    plan = narration_pipeline.build_plan(
        mode,
        scenes,
        highlights,
        material,
        resolved.layer(settings),
        # 超短钩子的可行性选景要在规划期知道每集有多长（钩子/CTA 预算放不放得下），
        # 不能等 TTS 实测回填才爆——2026-10-06 真机：61 字钩子把 CTA 顶出集尾。
        source_durations={
            str(episode["id"]): float(episode["duration"] or 0.0) for episode in episodes
        },
        spine=variant.spine,
        raw_options=raw_options,
        history_spans=history_spans,
        storyline=variant.storyline,
        promo_task=promo_task,
    )
    if not plan.timeline:
        # 空时间轴的方案渲染出来是一部 0 秒的片；规划期就该说清楚，不留到导出
        raise ValueError(
            f"取材集 {sorted(set(variant.episode_numbers))} 没有可用素材，这条角度出不了片"
        )
    plan = plan.model_copy(update={"promo_task": promo_task})
    if not policy.tts and variant.storyline is not None and plan.storyline is None:
        # 故事线拍点在素材里定位不到（引文对不上台词）时编排器退回老路径；
        # 选题期接地的故事线仍随方案落库，卡片能看出这条线为什么没按线剪。
        plan = plan.model_copy(update={"storyline": variant.storyline})
    _warn_high_overlap(context.notifier, plan, accepted_plans or [])
    if plan.narration_texts:
        # 规则类两个模式走不到这里（它们的编排器不产槽位），故 angle_block 恒为空串
        # 也不会被任何人读到——这不是"悄悄留了个空值"，是两族的会合点本来就用不上它。
        # material 按集分开传：跨集时间轴上每个槽位只能读它自己那一集的台词（Task 4 Step 3b）。
        # 标签读合并视图：文案提示词里的自称跟卡片名走（改过模式名、变体卡都一样）
        mode_label = mode_meta.merged_labels(settings).get(resolved.mode, mode)
        plan = copywriter.write_plan_copy(
            plan,
            material,
            settings,
            mode_label=mode_label,
            angle_block=angle_block,
            trace_dir=trace_dir,
        )
        # 相似度闸门（第一梯队①）：新稿与同模式已产稿高相似 → 换下一张策略卡
        # 避重重写一次 → 取相似度更低者（不新增时间预算，换血不换故事）。
        if past_copies:
            first_text = "\n".join(item.text for item in plan.narration_texts)
            if diversity.too_similar(first_text, past_copies):
                context.notifier.log(
                    "info",
                    f"{variant.name} 文案与已产稿过似（3-gram 相似度超阈），"
                    "换策略卡避重重写一次",
                )
                try:
                    alt = copywriter.write_plan_copy(
                        plan,
                        material,
                        settings,
                        mode_label=mode_label,
                        angle_block=angle_block,
                        trace_dir=trace_dir,
                        rewrite_notes="与旧稿表达过似：换开头方式与组织结构重写，"
                        "事实与取材不变",
                    )
                    alt_text = "\n".join(item.text for item in alt.narration_texts)
                    picked = diversity.least_similar(first_text, alt_text, past_copies)
                    if picked is alt_text:
                        plan = alt
                except Exception as exc:  # noqa: BLE001 - 避重重写失败保首稿
                    context.notifier.log(
                        "warning", f"避重重写失败保留首稿：{str(exc)[:100]}"
                    )
        plan = _rewrite_copy_until_retellable(
            context,
            plan,
            material,
            settings,
            mode_label=mode_meta.merged_labels(settings).get(resolved.mode, mode),
            angle_block=angle_block,
            trace_dir=trace_dir,
            angle_name=variant.name,
        )
    used_ids = sorted({segment.episode_id for segment in plan.timeline})
    plan = plan.model_copy(
        update={
            "arc": variant.arc,
            "promo_task": promo_task,
            "evidence_warnings": list(variant.evidence_warnings),
            "template_id": resolved.template_id,
            "template_version": resolved.version,
            "template_policy": resolved.snapshot(),
        }
    )
    # 模式结构审查 + 质量门收口放在最后：文案已定稿、时间轴已回填。
    return quality_gate.finalize(plan, material=material, episodes=used_ids), used_ids
