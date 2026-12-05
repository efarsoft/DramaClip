/** 任务喂数快照：features/jobs/JobsFeed 是唯一写入方，StatusBar 与 JobDrawer 只读。 */
import { create } from 'zustand';
import { onServiceEvent } from '../services/client';
import type { JobInfo, JobStatus } from '@dramaclip/protocol';

const ACTIVE_STATUSES: ReadonlySet<JobStatus> = new Set(['pending', 'running']);
const JOB_STATUSES: ReadonlySet<string> = new Set([
  'pending',
  'running',
  'completed',
  'failed',
  'cancelled',
]);
/** 与服务端 jobs.list limit 上限同值：事件 upsert 也不能把抽屉撑过这个数。 */
const MAX_JOBS = 200;

export function isActiveJob(job: JobInfo): boolean {
  return ACTIVE_STATUSES.has(job.status);
}

/** summarizeJobs 的返回形状（文件内私有：状态栏与抽屉消费的是函数，不引类型）。 */
interface JobsSummary {
  readonly active: number;
  readonly failed: number;
  /** 最新启动的在跑 job 的进度（状态栏「最高优先级」取 Newest-started 语义）；
   *  在跑 job 都不带进度时为 null，状态栏只显条数（缺席而非编 0）。 */
  readonly runningPercent: number | null;
}

/** 状态栏角标只吃这三个数；jobs 取不到时调用方显示「—」，不是 0。 */
export function summarizeJobs(jobs: readonly JobInfo[]): JobsSummary {
  let active = 0;
  let failed = 0;
  let newest: JobInfo | null = null;
  for (const job of jobs) {
    if (isActiveJob(job)) {
      active += 1;
      if (newest === null || job.created_at > newest.created_at) newest = job;
    } else if (job.status === 'failed') failed += 1;
  }
  const runningPercent = newest !== null ? Math.round(newest.progress) : null;
  return { active, failed, runningPercent };
}

/** 本会话业务日志（log.append 实时流）：按作业归档的滚动视图数据源。
 * 会话级、上限 200 条——事后可查的账在 export_jobs.degraded_notes（账在库层）。 */
export interface NotifyLogEntry {
  readonly jobId: string | null;
  readonly level: string;
  readonly message: string;
  readonly at: number;
}

/** 入列后的形态：多一个单调自增 id。滚动窗口滑出旧条目时整列前移、index 全变，
 * 渲染 key 必须钉在条目自己的身份上——否则每来一条新日志，199 行全量 remount。 */
export interface StoredNotifyLogEntry extends NotifyLogEntry {
  readonly id: number;
}

interface JobsState {
  jobs: readonly JobInfo[];
  /** jobs.list 最近一次是否取到。取不到 ≠ 空列表：未知时界面显示「—」，不假装 0。 */
  available: boolean;
  /** 取不到时的原因原文（进 title/详情，不截断）。 */
  error: string | null;
  /** 服务端毫秒时钟（时长/已耗时的唯一基准，不掺本机时钟）。 */
  serverTimeMs: number | null;
  drawerOpen: boolean;
  /** 快消费档计数（分析在跑/规划在跑等）：>0 时轮询节距 2s，否则 10s。 */
  fast: number;
  /** 手动刷新令牌：JobsFeed 监听后立即补一轮串行查询。 */
  refreshToken: number;
  requestRefresh: () => void;
  notifyLog: readonly StoredNotifyLogEntry[];
  appendNotifyLog: (entry: NotifyLogEntry) => void;
  /** 登记 fast 消费；返回释放函数（useEffect 清理直接返回它）。 */
  enterFast: () => (() => void);
  setSnapshot: (jobs: readonly JobInfo[], serverTimeMs: number) => void;
  /** 单条任务行变更（jobs.changed）：按 id 替换并按服务端同序重排。 */
  upsertJob: (job: JobInfo) => void;
  /** 高频进度（progress.update）：只改已有行，绝不凭一条进度消息新建任务。 */
  patchJobProgress: (jobId: string, percent: number, message?: string) => void;
  /** 清空记录成功后立即摘掉终态行：轮询已降频，不能等下一拍才消失。 */
  removeFinished: () => void;
  setUnavailable: (error: string) => void;
  setDrawerOpen: (open: boolean) => void;
}

/** notifyLog 条目的单调序号：进程内自增即可（会话级数据，重启归零无妨）。 */
let notifyLogSeq = 0;

export const useJobsStore = create<JobsState>((set) => ({
  jobs: [],
  available: false,
  error: null,
  serverTimeMs: null,
  drawerOpen: false,
  fast: 0,
  refreshToken: 0,
  requestRefresh: () => {
    set((state) => ({ refreshToken: state.refreshToken + 1 }));
  },
  notifyLog: [],
  appendNotifyLog: (entry) => {
    set((state) => ({
      notifyLog: [...state.notifyLog.slice(-199), { ...entry, id: (notifyLogSeq += 1) }],
    }));
  },
  enterFast: () => {
    set((state) => ({ fast: state.fast + 1 }));
    return () => {
      set((state) => ({ fast: Math.max(state.fast - 1, 0) }));
    };
  },
  setSnapshot: (jobs, serverTimeMs) => {
    set({ jobs, available: true, error: null, serverTimeMs });
  },
  upsertJob: (job) => {
    set((state) => {
      const previous = state.jobs.find((item) => item.id === job.id);
      // 事件可能乱序（旧状态迟到）；同一 id 只认 updated_at 更新的那一份。
      const chosen = previous !== undefined && previous.updated_at > job.updated_at ? previous : job;
      const next = state.jobs
        .filter((item) => item.id !== chosen.id)
        .concat(chosen)
        .sort(
          (a, b) =>
            b.updated_at - a.updated_at ||
            b.created_at - a.created_at ||
            a.id.localeCompare(b.id),
        )
        .slice(0, MAX_JOBS);
      return { jobs: next, available: true, error: null };
    });
  },
  patchJobProgress: (jobId, percent, message) => {
    if (!Number.isFinite(percent)) return;
    set((state) => {
      const target = state.jobs.find((item) => item.id === jobId);
      if (target === undefined) return state;
      const next = state.jobs.map((item) =>
        item.id === jobId
          ? {
              ...item,
              progress: Math.max(0, Math.min(100, percent)),
              label: message !== undefined && message !== '' ? message : item.label,
            }
          : item,
      );
      return { jobs: next };
    });
  },
  removeFinished: () => {
    set((state) => ({ jobs: state.jobs.filter(isActiveJob) }));
  },
  setUnavailable: (error) => {
    set({ available: false, error });
  },
  setDrawerOpen: (drawerOpen) => {
    set({ drawerOpen });
  },
}));


/** 从通知参数里取一份可用的 JobInfo；字段不齐就当没收到，不把坏数据塞进账。 */
function parseJob(raw: unknown): JobInfo | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const value = raw as Record<string, unknown>;
  if (typeof value.id !== 'string' || typeof value.type !== 'string') return null;
  if (typeof value.status !== 'string' || !JOB_STATUSES.has(value.status)) return null;
  if (typeof value.progress !== 'number' || typeof value.created_at !== 'number') return null;
  if (typeof value.updated_at !== 'number') return null;
  for (const key of ['ref_id', 'label', 'error'] as const) {
    const field = value[key];
    if (field !== undefined && field !== null && typeof field !== 'string') return null;
  }
  if (value.compute !== undefined && value.compute !== null && !Array.isArray(value.compute)) {
    return null;
  }
  return value as unknown as JobInfo;
}

/** 订阅任务事件：jobs.changed 做行 upsert，progress.update 只 patch 进度。
 *  JobsFeed 的轮询仍保留，作为事件丢失/服务重连后的兜底。 */
export function subscribeLiveJobs(): () => void {
  return onServiceEvent((event) => {
    if (event.type !== 'notification') return;
    const state = useJobsStore.getState();
    if (event.method === 'jobs.changed') {
      const job = parseJob(event.params.job);
      if (job !== null) state.upsertJob(job);
      return;
    }
    if (event.method === 'jobs.cleared') {
      state.removeFinished();
      return;
    }
    if (event.method === 'progress.update') {
      if (typeof event.params.job_id !== 'string' || typeof event.params.percent !== 'number') return;
      state.patchJobProgress(
        event.params.job_id,
        event.params.percent,
        typeof event.params.message === 'string' ? event.params.message : undefined,
      );
    }
  });
}

/** 订阅 log.append → notifyLog（在 App 装配一次，返回取消函数）。 */
export function subscribeNotifyLog(): () => void {
  return onServiceEvent((event) => {
    if (event.type !== 'notification' || event.method !== 'log.append') return;
    const params = event.params as { level?: unknown; message?: unknown; job_id?: unknown };
    useJobsStore.getState().appendNotifyLog({
      jobId: typeof params.job_id === 'string' ? params.job_id : null,
      level: typeof params.level === 'string' ? params.level : 'info',
      message: typeof params.message === 'string' ? params.message : '',
      at: Date.now(),
    });
  });
}
