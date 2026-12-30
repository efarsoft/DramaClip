/** 项目级自动链（production_chains）前端视图模型与纯状态映射。
 *
 * 字段与后端 protocol/schemas/production_chain.json 保持 snake_case 一致；这里只放
 * 不发请求、不碰定时器的选择/文案/操作位推导，轮询与动作在 hook / 组件层接入。
 */

export type ChainStatus =
  | 'enrolled'
  | 'running'
  | 'waiting_human'
  | 'paused'
  | 'done'
  | 'failed_fatal'
  | 'cancelled';

export type ChainStage = 'analyzing' | 'planning' | 'exporting' | 'rendering' | '';

export type ChainTrigger = 'import' | 'manual' | 'gateway';

/** 状态条可发起的三个控制动作；与 production_chain 的 pause/resume/cancel RPC 对齐。 */
export type ChainControlAction = 'pause' | 'resume' | 'cancel';

export interface ChainWaitingItem {
  reason_code: string;
  message: string;
  plan_id?: string | null;
  episode_id?: string | null;
  created_at?: number;
  updated_at?: number;
}

export interface ChainTotals {
  submitted?: number;
  deduped?: number;
  skipped?: number;
  rejected?: number;
  failed_transient?: number;
  failed_fatal?: number;
  failure_streak?: number;
  used?: number;
  rendered_completed?: number;
  render_failed?: number;
  render_cancelled?: number;
  [key: string]: unknown;
}

export interface ProductionChain {
  id: string;
  project_id: string;
  trigger_source: ChainTrigger;
  status: ChainStatus;
  stage: ChainStage;
  settings: Record<string, unknown>;
  scope: Record<string, unknown>;
  plan_batch_id?: string | null;
  export_batch_id?: string | null;
  totals: ChainTotals;
  waiting: ChainWaitingItem[];
  stop_reason: string;
  version: number;
  created_at: number;
  updated_at: number;
  finished_at?: number | null;
}

export const TERMINAL_STATUSES: ReadonlySet<string> = new Set([
  'done',
  'failed_fatal',
  'cancelled',
]);

/** 仍占用项目、可被后台推进或需要人处理的状态；终态历史不在内。 */
export const ACTIVE_STATUSES: ReadonlySet<string> = new Set([
  'enrolled',
  'running',
  'waiting_human',
  'paused',
]);

const STAGE_LABELS: Record<string, string> = {
  analyzing: '自动分析中',
  planning: '规划方案中',
  exporting: '自动出片中',
  rendering: '渲染成片中',
};

export function isActiveChain(chain: ProductionChain): boolean {
  return ACTIVE_STATUSES.has(chain.status);
}

/** 后台对账器会自动推进的状态；全局暂停闸只门控这些链。 */
export const RUNNABLE_STATUSES: ReadonlySet<string> = new Set([
  'enrolled',
  'running',
]);

export function isRunnableChain(chain: ProductionChain): boolean {
  return RUNNABLE_STATUSES.has(chain.status);
}

/** 只读设置开关：与后端 config.get_bool 真值集对齐；缺键、脏值与非字符串按关闭。 */
export function parseSwitchValue(raw: unknown): boolean {
  if (typeof raw === 'boolean') return raw;
  if (typeof raw !== 'string') return false;
  return ['1', 'true', 'on', 'yes'].includes(raw.trim().toLowerCase());
}

/** 列表按创建时间倒序：取第一条未终结链作为自动驾驶条对象；没有返回 null。 */
export function selectActiveChain(
  chains: readonly ProductionChain[] | null | undefined,
): ProductionChain | null {
  for (const chain of chains ?? []) {
    if (isActiveChain(chain)) return chain;
  }
  return null;
}

/** 需要召回人工的终态：致命错误（额度/鉴权/磁盘/熔断）停下后仍要在状态条留痕。 */
const ATTENTION_TERMINAL_STATUSES: ReadonlySet<string> = new Set(['failed_fatal']);

/**
 * 自动驾驶条的可见链选择：优先唯一活跃链（含待人工/暂停）；没有活跃链时，
 * 取最近一条致命终态用于召回。done/cancelled 不常驻——成片记录与作业抽屉已承载结果。
 * 入参按后端 list 约定为新→旧；返回的致命链是最新一条。
 */
export function selectAutopilotChain(
  chains: readonly ProductionChain[] | null | undefined,
): ProductionChain | null {
  let latestFatal: ProductionChain | null = null;
  for (const item of chains ?? []) {
    if (isActiveChain(item)) return item;
    if (latestFatal === null && ATTENTION_TERMINAL_STATUSES.has(item.status)) {
      latestFatal = item;
    }
  }
  return latestFatal;
}

/** 待处理项能否深链回审查定位：只有带方案 id 的内容类原因可跳，其余只陈述。 */
export function waitingPlanId(item: ChainWaitingItem): string | null {
  return typeof item.plan_id === 'string' && item.plan_id.length > 0 ? item.plan_id : null;
}

/** 无单一责任方案、但有明确处理入口的召回原因；kind 由 Host 映射到具体路由。 */
export type WaitingActionKind =
  | 'asrEngine'
  | 'ttsEngine'
  | 'autopilotBudget'
  | 'analysis'
  | 'planning'
  | 'works';

export interface WaitingReasonAction {
  kind: WaitingActionKind;
  label: string;
}

/**
 * 原因码 → 可执行入口。只收录目标页能真正解决该阻塞的码：
 * 引擎不可用去对应引擎域，预算帽去自动档设置，取材/规划缺口回对应剧内阶段。
 * 致命错误、连败熔断、取消/空批等聚合或环境口径不臆造单一跳转，仍只展示文案。
 */
const REASON_ACTIONS: Partial<Record<string, WaitingReasonAction>> = {
  asr_unavailable: { kind: 'asrEngine', label: '检查转写引擎' },
  voice_unavailable: { kind: 'ttsEngine', label: '检查配音引擎' },
  export_budget_cap: { kind: 'autopilotBudget', label: '调整出片上限' },
  plan_defaults_missing: { kind: 'planning', label: '补规划参数' },
  no_analyzed_episode: { kind: 'analysis', label: '去分析' },
  analysis_failed: { kind: 'analysis', label: '查看分析' },
  selfcheck_failed: { kind: 'works', label: '去成片库核对' },
};

export function waitingReasonAction(item: ChainWaitingItem): WaitingReasonAction | null {
  return REASON_ACTIONS[item.reason_code] ?? null;
}

export interface ChainHeadline {
  /** 语义色调，供状态条映射到 AntD Tag/Alert type，避免组件各自猜状态。 */
  tone: 'default' | 'processing' | 'warning' | 'success' | 'error';
  title: string;
  /** 计数补充行（已提交/渲染完成/失败等）；无可靠口径时为 null，不编数字。 */
  detail: string | null;
}

function numberOrZero(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

function progressDetail(chain: ProductionChain): string | null {
  const totals = chain.totals;
  if (chain.stage === 'rendering') {
    const completed = numberOrZero(totals.rendered_completed);
    const failed = numberOrZero(totals.render_failed);
    if (completed === 0 && failed === 0) return null;
    const parts = [`已成片 ${String(completed)}`];
    if (failed > 0) parts.push(`失败 ${String(failed)}`);
    return parts.join(' · ');
  }
  if (chain.stage === 'exporting') {
    const submitted = numberOrZero(totals.submitted);
    const rejected = numberOrZero(totals.rejected);
    const skipped = numberOrZero(totals.skipped);
    if (submitted === 0 && rejected === 0 && skipped === 0) return null;
    const parts = [`已提交 ${String(submitted)}`];
    if (skipped > 0) parts.push(`跳过 ${String(skipped)}`);
    if (rejected > 0) parts.push(`未准入 ${String(rejected)}`);
    return parts.join(' · ');
  }
  return null;
}

/** 链状态 → 自动驾驶条主文案与计数；waiting 项数与后端 waiting_json 对齐。 */
export function describeChain(chain: ProductionChain): ChainHeadline {
  const waitingCount = chain.waiting.length;
  const detail = progressDetail(chain);

  switch (chain.status) {
    case 'enrolled':
      return { tone: 'processing', title: '已加入自动队列，等待开始', detail };
    case 'paused':
      return { tone: 'default', title: '自动出片已暂停', detail };
    case 'waiting_human':
      return {
        tone: 'warning',
        title: waitingCount > 0 ? `待你处理 ${String(waitingCount)} 项后继续` : '等待人工处理',
        detail,
      };
    case 'done':
      return { tone: 'success', title: '自动出片已完成', detail };
    case 'failed_fatal':
      return { tone: 'error', title: '遇到不可恢复错误，已停止', detail };
    case 'cancelled':
      return { tone: 'default', title: '自动出片已终止', detail };
    case 'running':
    default: {
      const stageLabel = STAGE_LABELS[chain.stage] ?? '自动推进中';
      return { tone: 'processing', title: stageLabel, detail };
    }
  }
}

export interface ChainControls {
  canPause: boolean;
  canResume: boolean;
  canCancel: boolean;
}

/** 操作位严格跟随后端生命周期白名单：终态无动作，待人工/暂停可继续，活跃可暂停/终止。 */
export function chainControls(chain: ProductionChain): ChainControls {
  const status = chain.status;
  return {
    canPause: status === 'enrolled' || status === 'running',
    canResume: status === 'paused' || status === 'waiting_human',
    canCancel: !TERMINAL_STATUSES.has(status),
  };
}
