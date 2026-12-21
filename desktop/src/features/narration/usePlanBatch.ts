/** 阶段③「规划」：narration.plan_variants 产出本批 K 条方案，轮询作业按批次取回。
 *
 * 轮询期间方案**增量可见**（服务端逐条落库）且失败明细即时透出（jobs.error 由
 * 服务端 append_detail 运行中追加）——「规划队列」靠这两路数据逐行点亮状态。
 * 页面重进时按项目找回在跑的规划作业并重新挂上轮询：服务端任务在后台继续，
 * 队列不因导航丢失。提交规格（模式×条数×叙事任务）随项目设置持久化（服务端创建批次时
 * 写入 last_plan_batch，重进时从项目详情读回）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { NarrationMode, NarrationPlan, PromoTask } from '@dramaclip/protocol';
import { analysisApi, jobsApi, narrationApi, projectApi } from '../../services/client';
import { useJobsStore } from '../../stores/jobs';
import { POLL_INTERVAL_MS, isTerminal, reasonOr, sleep } from './poll';
import {
  DEFAULT_RAW_CLIP_OPTIONS,
  normalizeRawClipOptions,
  rawClipOptionsToWire,
  type RawClipGeneration,
} from './rawClipOptions';
import { usePlanReroll } from './usePlanReroll';

/** 规划面板「本次证据口径」：'' = 跟随全局/项目设置；其余仅作用于本次规划作业。 */
export type PlanEvidenceMode = 'strict' | 'loose' | 'warn' | '';

export interface PlanBatchSpec {
  modes: NarrationMode[];
  k: number;
  /** 一剧三版的叙事任务，可多选：每个目标各出 k 条，至少选一个。 */
  promoTasks: PromoTask[];
  /** 显式取材集；null=全部已分析集。 */
  episodeIds: string[] | null;
  /** 纯原片软时长/取材/避重参数。 */
  rawOptions: RawClipGeneration;
}

export interface PlanBatch {
  planning: boolean;
  percent: number;
  stageText: string;
  /** 本批已成功落库的方案（轮询期间逐条增长）。 */
  plans: NarrationPlan[];
  /** 本批作业的失败明细原文（运行中即追加；终态为权威全文）。 */
  failDetail: string;
  /** 本批作业 id（规划队列按它过滤方案与读失败明细）。 */
  batchId: string | null;
  /** 提交规格（模式×条数×叙事任务）：在跑时从项目设置恢复，供规划队列画骨架。 */
  spec: PlanBatchSpec | null;
  error: string;
  run: (
    modes: NarrationMode[],
    k: number,
    promoTasks?: PromoTask[],
    episodeIds?: readonly string[] | null,
    rawOptions?: RawClipGeneration,
    evidenceMode?: PlanEvidenceMode,
  ) => Promise<void>;
  /** 重掷单条：同模式产出 1 条新方案、排除被掷掉的那条（粒度定案=单条不是整批）。 */
  rerollOne: (plan: NarrationPlan) => Promise<void>;
  /** 批量重掷（只重掷体检不过的那几条）：逐条串行，不并发烧算力。 */
  rerollMany: (targets: readonly NarrationPlan[]) => Promise<void>;
  cancel: () => Promise<void>;
}

/** 没有在跑作业：页面只呈现**最近一批**方案——跨批全量刷屏没人看得过来，
 * 旧批次仍在库里（多次「生成方案」按批次累积落库），按 created_at 找最新一批圈定。 */
function latestBatch(all: NarrationPlan[]): { batchId: string | null; plans: NarrationPlan[] } {
  const latest = all.reduce<NarrationPlan | null>(
    (acc, p) => (acc === null || p.created_at > acc.created_at ? p : acc),
    null,
  );
  const batchId = latest?.batch_id ?? null;
  return { batchId, plans: batchId === null ? all : all.filter((p) => p.batch_id === batchId) };
}

/** 一剧三版的目标值域（与 protocol 的 PromoTask 同形）。 */
const PROMO_TASKS: readonly PromoTask[] = ['pull_new', 'follow_next', 'retain'];

/** 把设置里读回的目标收成合法数组：新批次是 promo_tasks，旧批次只有单值 promo_task。 */
function restoredTasks(stored: object): PromoTask[] {
  const list: unknown = (stored as { promo_tasks?: unknown }).promo_tasks;
  const raw = Array.isArray(list)
    ? list
    : [(stored as { promo_task?: unknown }).promo_task];
  const tasks = raw.filter(
    (item): item is PromoTask => PROMO_TASKS.some((task) => task === item),
  );
  const unique = [...new Set(tasks)];
  return unique.length > 0 ? unique : ['pull_new'];
}

/** 在跑批次的提交规格从项目设置恢复（服务端创建批次时写入 last_plan_batch）；
 * 键缺失/形状不对返回 null（骨架显示退化，不报错）。 */
async function restoreSpec(projectId: string): Promise<PlanBatchSpec | null> {
  const detail = await projectApi.get(projectId);
  const stored: unknown = detail.project.settings?.last_plan_batch;
  if (!(stored instanceof Object) || !Array.isArray((stored as { modes?: unknown }).modes)) {
    return null;
  }
  const k: unknown = (stored as { k?: unknown }).k;
  const rawEpisodeIds = (stored as { episode_ids?: unknown }).episode_ids;
  const episodeIds = Array.isArray(rawEpisodeIds)
    ? rawEpisodeIds.filter((id): id is string => typeof id === 'string')
    : null;
  const rawOptions = normalizeRawClipOptions(
    (stored as { raw_options?: Parameters<typeof normalizeRawClipOptions>[0] }).raw_options,
  );
  return {
    modes: (stored as { modes: NarrationMode[] }).modes,
    k: typeof k === 'number' ? k : 1,
    promoTasks: restoredTasks(stored),
    episodeIds,
    rawOptions,
  };
}

type JobRow = Awaited<ReturnType<typeof jobsApi.list>>['jobs'][number];

async function submitPlanBatch(
  projectId: string,
  modes: NarrationMode[],
  k: number,
  tasks: PromoTask[],
  episodeIds: readonly string[] | null,
  rawOptions: RawClipGeneration,
  evidenceMode: PlanEvidenceMode = '',
): Promise<{ job_id: string; batch_id: string }> {
  const scopedEpisodeIds = episodeIds && episodeIds.length > 0 ? [...episodeIds] : null;
  return narrationApi.planVariants(projectId, modes, k, undefined, tasks, {
    episodeIds: scopedEpisodeIds,
    rawOptions: rawClipOptionsToWire(rawOptions),
    // 仅在用户显式选了本次档位时覆盖；跟随默认时不带 evidence，服务端读全局/项目设置。
    ...(evidenceMode !== '' ? { evidence: { mode: evidenceMode } } : {}),
  });
}

async function rerollManySequentially(
  rerollOne: (plan: NarrationPlan) => Promise<void>,
  targets: readonly NarrationPlan[],
): Promise<void> {
  for (const plan of targets) await rerollOne(plan);
}

interface PlanPollPorts {
  readonly projectId: string;
  readonly tick: (progress: number, message: string, error: string) => void;
  readonly plans: (plans: NarrationPlan[]) => void;
  readonly fail: (reason: string) => void;
}

/** 轮询一只规划作业直到终态：进度/明细逐拍回写，方案增量取回（run / 重进共用）。 */
async function pollPlanJob(jobId: string, batch: string, ports: PlanPollPorts): Promise<void> {
  for (;;) {
    const job = await analysisApi.status(jobId);
    ports.tick(job.progress, job.message ?? '', job.error ?? '');
    ports.plans(await narrationApi.listPlans(ports.projectId, batch));
    if (job.status === 'completed' || job.status === 'cancelled') return;
    if (isTerminal(job.status)) {
      ports.fail(reasonOr(job.error ?? undefined, reasonOr(job.message, `规划作业${job.status}`)));
      return;
    }
    await sleep(POLL_INTERVAL_MS);
  }
}

interface ResumePorts {
  readonly projectId: string;
  readonly stopped: () => boolean;
  readonly pollUntilTerminal: (jobId: string, batch: string) => Promise<void>;
  readonly showLatest: (batchId: string | null, plans: NarrationPlan[]) => void;
  readonly showActive: (active: JobRow, plans: NarrationPlan[]) => void;
  readonly applySpec: (spec: PlanBatchSpec) => void;
}

interface ResumeSetters {
  readonly projectId: string;
  readonly jobIdRef: { current: string | null };
  readonly pollUntilTerminal: (jobId: string, batch: string) => Promise<void>;
  readonly setBatchId: (id: string | null) => void;
  readonly setPlans: (plans: NarrationPlan[]) => void;
  readonly setPlanning: (value: boolean) => void;
  readonly setPercent: (value: number) => void;
  readonly setStageText: (value: string) => void;
  readonly setFailDetail: (value: string) => void;
  readonly setSpec: (spec: PlanBatchSpec) => void;
}

/** 页面重进：先找回在跑的规划作业（type=narration + 同 ref_id + 未终态）重新挂轮询；
 *  没有在跑作业时也要把库里已有方案捞回来——方案是持久资产，不该随导航消失。
 *  卸载守卫必须经 stopped() 读：立即调用的异步 IIFE 按 IIFE 声明点内联分析，
 *  let 布尔和对象属性都会被初始值收窄成字面量 false；函数返回类型不参与收窄。 */
function useResumeBatch(ports: ResumeSetters): void {
  const {
    projectId,
    jobIdRef,
    pollUntilTerminal,
    setBatchId,
    setPlans,
    setPlanning,
    setPercent,
    setStageText,
    setFailDetail,
    setSpec,
  } = ports;
  useEffect(() => {
    if (projectId === '' || jobIdRef.current !== null) return;
    const guard: { cancelled: boolean } = { cancelled: false };
    const stopped = (): boolean => guard.cancelled;
    void (async (): Promise<void> => {
      try {
        await resumeActiveBatch({
          projectId,
          stopped,
          pollUntilTerminal,
          showLatest: (batch, list) => {
            setBatchId(batch);
            setPlans(list);
          },
          showActive: (active, list) => {
            jobIdRef.current = active.id;
            setBatchId(active.id);
            setPlanning(true);
            setPercent(active.progress);
            setStageText(active.label ?? '');
            setFailDetail(active.error ?? '');
            setPlans(list);
          },
          applySpec: setSpec,
        });
      } catch {
        // 找回失败按「没有在跑作业」处理：不打扰用户
      } finally {
        if (!stopped()) {
          setPlanning(false);
          setStageText('');
        }
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [
    jobIdRef,
    pollUntilTerminal,
    projectId,
    setBatchId,
    setFailDetail,
    setPercent,
    setPlans,
    setPlanning,
    setSpec,
    setStageText,
  ]);
}

/** 重进页面时找回家的路：有在跑作业 → 重新挂轮询；没有 → 把库里最近一批捞回来。 */
async function resumeActiveBatch(ports: ResumePorts): Promise<void> {
  const { jobs } = await jobsApi.list(20, true);
  if (ports.stopped()) return;
  const active = jobs.find(
    (job) =>
      job.type === 'narration'
      && job.ref_id === ports.projectId
      && (job.status === 'running' || job.status === 'pending'),
  );
  const all = await narrationApi.listPlans(ports.projectId);
  if (ports.stopped()) return;
  if (active === undefined) {
    const picked = latestBatch(all);
    ports.showLatest(picked.batchId, picked.plans);
    return;
  }
  ports.showActive(active, all.filter((p) => p.batch_id === active.id));
  const restored = await restoreSpec(ports.projectId).catch((): PlanBatchSpec | null => null);
  if (restored !== null && !ports.stopped()) ports.applySpec(restored);
  if (ports.stopped()) return;
  await ports.pollUntilTerminal(active.id, active.id);
}

export function usePlanBatch(projectId: string): PlanBatch {
  const [planning, setPlanning] = useState(false);
  const [percent, setPercent] = useState(0);
  const [stageText, setStageText] = useState('');
  const [plans, setPlans] = useState<NarrationPlan[]>([]);
  const [failDetail, setFailDetail] = useState('');
  const [batchId, setBatchId] = useState<string | null>(null);
  const [spec, setSpec] = useState<PlanBatchSpec | null>(null);
  const [error, setError] = useState('');
  const jobIdRef = useRef<string | null>(null);
  /** 占用闸：一次只跑一只规划/重掷作业。用 ref，批量重掷串行调用时才看得见上一次的占用。 */
  const busyRef = useRef(false);
  const enterFast = useJobsStore((state) => state.enterFast);
  useEffect(() => {
    if (!planning) return;
    return enterFast();
  }, [enterFast, planning]);

  const cancel = useCallback(async (): Promise<void> => {
    const jobId = jobIdRef.current;
    if (jobId === null) return;
    await jobsApi.cancel(jobId);
  }, []);

  /** 轮询一只规划作业直到终态：方案增量取回 + 失败明细透出（run/resume 共用）。 */
  const pollUntilTerminal = useCallback(
    (jobId: string, batch: string): Promise<void> =>
      pollPlanJob(jobId, batch, {
        projectId,
        tick: (progress, message, detail) => {
          setPercent(progress);
          setStageText(message);
          setFailDetail(detail);
        },
        plans: setPlans,
        fail: setError,
      }),
    [projectId],
  );

  const run = useCallback(
    async (
      modes: NarrationMode[], k: number,
      promoTasks: PromoTask[] = ['pull_new'],
      episodeIds: readonly string[] | null = null,
      rawOptions: RawClipGeneration = DEFAULT_RAW_CLIP_OPTIONS,
      evidenceMode: PlanEvidenceMode = '',
    ): Promise<void> => {
      if (modes.length === 0 || busyRef.current) return;
      const tasks: PromoTask[] = promoTasks.length > 0 ? [...promoTasks] : ['pull_new'];
      busyRef.current = true;
      setPlanning(true);
      setPlans([]);
      setError('');
      setPercent(0);
      setFailDetail('');
      setStageText('提交规划任务');
      try {
        const { job_id: jobId, batch_id: batch } = await submitPlanBatch(
          projectId, modes, k, tasks, episodeIds, rawOptions, evidenceMode,
        );
        jobIdRef.current = jobId;
        setBatchId(batch);
        setSpec({
          modes: [...modes],
          k,
          promoTasks: tasks,
          episodeIds: episodeIds && episodeIds.length > 0 ? [...episodeIds] : null,
          rawOptions,
        });
        await pollUntilTerminal(jobId, batch);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        jobIdRef.current = null;
        busyRef.current = false;
        setPlanning(false);
        setStageText('');
      }
    },
    [pollUntilTerminal, projectId],
  );

  // 页面重进：先找回在跑的规划作业重新挂轮询，没有就捞回库里最近一批（见 useResumeBatch）
  useResumeBatch({
    projectId,
    jobIdRef,
    pollUntilTerminal,
    setBatchId,
    setPlans,
    setPlanning,
    setPercent,
    setStageText,
    setFailDetail,
    setSpec,
  });

  const rerollOne = usePlanReroll({
    projectId,
    busyRef,
    jobIdRef,
    setPlanning,
    setError,
    setFailDetail,
    setStageText,
    setPlans,
  });

  // 只重掷体检不过的那几条：串行跑（一条一个作业），失败不中断后面的——用户要的是
  // 「把那几条换掉」，不是「换一条就停」。
  const rerollMany = useCallback(
    (targets: readonly NarrationPlan[]) => rerollManySequentially(rerollOne, targets),
    [rerollOne],
  );

  return {
    planning,
    percent,
    stageText,
    plans,
    failDetail,
    batchId,
    spec,
    error,
    run,
    rerollOne,
    rerollMany,
    cancel,
  };
}
