/** 导出终态系统通知：窗口在后台时，导出完成/失败弹 OS 通知。
 *
 * 事件源是与任务抽屉同一条 jobs.changed 流（stores/jobs.ts）；这里只认
 * type=export 且状态翻到 completed/failed 的任务，按 job id 幂等（事件可能重放）。
 * 偏好每次终态实时读 settings（desktop.notify_export_done），避免跨页保存后的缓存过期。
 * 手动取消（cancelled）不通知——用户自己点的取消不需要召回。
 */
import { onServiceEvent, rpc } from '../../services/client';
import type { ServiceEvent } from '@dramaclip/protocol';

export const NOTIFY_SETTING_KEY = 'desktop.notify_export_done';

export type ExportOutcome = 'completed' | 'failed';

export interface ExportTerminal {
  readonly jobId: string;
  readonly outcome: ExportOutcome;
  readonly title: string;
  readonly body: string;
}

interface JobLike {
  id?: unknown;
  type?: unknown;
  status?: unknown;
  label?: unknown;
  error?: unknown;
}

/** 从一条 service 事件里识别导出终态；不满足（非导出/未终态/坏数据）返回 null。 */
export function classifyExportTerminal(event: ServiceEvent): ExportTerminal | null {
  if (event.type !== 'notification' || event.method !== 'jobs.changed') return null;
  const job = (event.params as { job?: unknown } | undefined)?.job;
  if (typeof job !== 'object' || job === null) return null;
  const value = job as JobLike;
  if (value.type !== 'export' || typeof value.id !== 'string') return null;
  if (value.status !== 'completed' && value.status !== 'failed') return null;

  const label = typeof value.label === 'string' && value.label.trim() !== '' ? value.label : '';
  if (value.status === 'completed') {
    return {
      jobId: value.id,
      outcome: 'completed',
      title: '成片导出完成',
      body: label || '导出任务已完成，可在成片库查看。',
    };
  }
  const error = typeof value.error === 'string' && value.error.trim() !== '' ? value.error : '';
  return {
    jobId: value.id,
    outcome: 'failed',
    title: '导出失败',
    body: error || label || '导出任务失败，可在任务中心查看原因。',
  };
}

function truthy(value: string | undefined): boolean {
  return ['1', 'true', 'on', 'yes'].includes((value ?? '').trim().toLowerCase());
}

function showOsNotification(title: string, body: string): void {
  try {
    if (typeof Notification === 'undefined') return;
    if (Notification.permission === 'denied') return;
    const notification = new Notification(title, { body });
    notification.onclick = () => {
      try {
        window.focus();
      } catch {
        // 某些宿主不允许脚本 focus，忽略——通知本身已完成召回。
      }
    };
  } catch {
    // 通知是增强能力：宿主不支持/权限异常都不得影响任务流。
  }
}

export interface ExportNotificationDeps {
  /** 窗口是否在后台（document.hidden）；测试注入。 */
  isHidden?: () => boolean;
  /** 读通知开关；测试注入。 */
  readEnabled?: () => Promise<boolean>;
  /** 实际弹通知；测试注入。 */
  notify?: (title: string, body: string) => void;
}

/** 订阅导出终态并按条件通知；返回取消订阅函数（在 App 装配一次）。 */
export function startExportNotifications(deps: ExportNotificationDeps = {}): () => void {
  const isHidden = deps.isHidden ?? (() => typeof document !== 'undefined' && document.hidden);
  const readEnabled =
    deps.readEnabled ??
    (async () => {
      const settings = await rpc<Record<string, string>>('settings.get');
      return truthy(settings[NOTIFY_SETTING_KEY]);
    });
  const notify = deps.notify ?? showOsNotification;
  const notified = new Set<string>();

  let unsubscribe: () => void;
  try {
    unsubscribe = onServiceEvent((event) => {
    const terminal = classifyExportTerminal(event);
    if (terminal === null) return;
    const dedupeKey = `${terminal.jobId}:${terminal.outcome}`;
    if (notified.has(dedupeKey)) return;
    notified.add(dedupeKey);
    // 正在看应用时不弹系统通知（任务中心已有实时进度与终态）。
    if (!isHidden()) return;
    void readEnabled()
      .then((enabled) => {
        if (enabled) notify(terminal.title, terminal.body);
      })
      .catch(() => {
        // 设置读不到（服务重启中）不弹，避免按默认值打扰；终态在任务中心仍可见。
      });
    });
  } catch {
    // 桥未就绪（测试/极早期）时不订阅；通知是增强能力，不能拖垮外壳。
    return () => undefined;
  }
  return unsubscribe;
}
