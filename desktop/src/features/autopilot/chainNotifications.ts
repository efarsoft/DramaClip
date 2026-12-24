/** 自动链召回系统通知：窗口在后台时，链转入待人工/致命/完成弹一条 OS 通知。
 *
 * 事件源是后台对账器在关键状态转换时推送的 production_chain.changed（用户手动
 * 暂停/终止不发）。按 链id+version+status 内存去重，事件重放或多窗口不重复弹；
 * 正在看应用（document.hidden=false）时不弹——剧内状态条已承载，避免前台打扰。
 * 偏好每次实时读 desktop.notify_autopilot；读不到时按默认开启处理（该键有服务端默认值）。
 * 点击通知聚焦窗口并深链回该剧：有责任方案回审查，完成回成片库，其余回剧空间顶部状态条。
 */
import { onServiceEvent, rpc } from '../../services/client';
import type { ServiceEvent } from '@dramaclip/protocol';
import {
  dramaEntryPath,
  dramaExportsPath,
  dramaReviewPath,
} from '../../app/routes';
import { waitingPlanId, type ProductionChain } from './chainModel';

export const AUTOPILOT_NOTIFY_KEY = 'desktop.notify_autopilot';

const NOTIFY_STATUSES: ReadonlySet<ProductionChain['status']> = new Set([
  'waiting_human',
  'failed_fatal',
  'done',
]);

export interface ChainNotification {
  /** 去重键：同一链同一版本同一终态只通知一次。 */
  dedupeKey: string;
  projectId: string;
  title: string;
  body: string;
  /** 点击通知后跳转的剧内路径（HashRouter 路径）。 */
  path: string;
}

function asChain(params: Record<string, unknown> | undefined): ProductionChain | null {
  const chain = params?.chain;
  if (typeof chain !== 'object' || chain === null) return null;
  return chain as ProductionChain;
}

function firstWaitingMessage(chain: ProductionChain): string {
  for (const item of chain.waiting) {
    if (typeof item.message === 'string' && item.message.trim() !== '') return item.message;
  }
  return '';
}

function firstPlanId(chain: ProductionChain): string | null {
  for (const item of chain.waiting) {
    const planId = waitingPlanId(item);
    if (planId !== null) return planId;
  }
  return null;
}

function buildPath(chain: ProductionChain): string {
  if (chain.status === 'done') return dramaExportsPath(chain.project_id);
  const planId = firstPlanId(chain);
  if (planId !== null) return dramaReviewPath(chain.project_id, planId);
  // 引擎/预算/取材等聚合原因没有单一方案：落剧空间，顶部自动驾驶条给出处理动作。
  return dramaEntryPath(chain.project_id);
}

/** 从一条服务事件识别需要召回的链终态；不满足返回 null。 */
export function classifyChainEvent(event: ServiceEvent): ChainNotification | null {
  if (event.type !== 'notification' || event.method !== 'production_chain.changed') {
    return null;
  }
  const chain = asChain(event.params);
  if (chain === null || !NOTIFY_STATUSES.has(chain.status)) return null;

  const waitingCount = chain.waiting.length;
  const firstMessage = firstWaitingMessage(chain);
  let title: string;
  let body: string;

  if (chain.status === 'waiting_human') {
    title = '自动出片需要你处理';
    if (firstMessage !== '') {
      body = waitingCount > 1 ? `${firstMessage}（共 ${String(waitingCount)} 项）` : firstMessage;
    } else {
      body = '有环节需要处理后才能继续，回到剧内查看。';
    }
  } else if (chain.status === 'failed_fatal') {
    title = '自动出片已停止';
    body = firstMessage || '遇到不可恢复错误，可在剧内查看原因后处理。';
  } else {
    title = '自动出片已完成';
    const rendered = chain.totals.rendered_completed;
    body =
      typeof rendered === 'number' && rendered > 0
        ? `已成片 ${String(rendered)} 条，可在成片库查看。`
        : '成片已生成，可在成片库查看。';
  }

  return {
    dedupeKey: `${chain.id}:${String(chain.version)}:${chain.status}`,
    projectId: chain.project_id,
    title,
    body,
    path: buildPath(chain),
  };
}

/** 仅明确假值关闭；缺键/无法识别的值按开启，避免脏配置把硬阻断召回静默掉。 */
function settingEnabled(raw: string | undefined): boolean {
  if (raw === undefined) return true;
  return !['0', 'false', 'off', 'no'].includes(raw.trim().toLowerCase());
}

/** 通知点击行为：聚焦窗口并执行外部传入的路由跳转。 */
function showOsNotification(
  title: string,
  body: string,
  onClick: () => void,
): void {
  try {
    if (typeof Notification === 'undefined' || Notification.permission === 'denied') return;
    const notification = new Notification(title, { body });
    notification.onclick = () => {
      try {
        window.focus();
      } catch {
        // 某些宿主不允许脚本 focus，忽略——点击跳转仍执行。
      }
      onClick();
    };
  } catch {
    // 通知是增强能力：宿主不支持/权限异常都不得影响自动链与外壳。
  }
}

export interface ChainNotificationDeps {
  isHidden?: () => boolean;
  /** 读通知开关；测试注入。缺省实时读 settings，读失败按默认开启。 */
  readEnabled?: () => Promise<boolean>;
  /** 实际展示通知（含点击回调）；测试注入以捕获点击。 */
  notify?: (title: string, body: string, onClick: () => void) => void;
  /** 点击通知后的跳转，通常由路由内组件传 navigate(path)。 */
  onOpen?: (path: string) => void;
}

/** 订阅链终态事件并按前后台/开关/去重条件通知；返回取消订阅（App 装配一次）。 */
export function startChainNotifications(deps: ChainNotificationDeps = {}): () => void {
  const isHidden = deps.isHidden ?? (() => typeof document !== 'undefined' && document.hidden);
  const readEnabled =
    deps.readEnabled ??
    (async () => {
      try {
        const settings = await rpc<Record<string, string>>('settings.get');
        return settingEnabled(settings[AUTOPILOT_NOTIFY_KEY]);
      } catch {
        return true;
      }
    });
  const notify = deps.notify ?? ((title, body, onClick) => { showOsNotification(title, body, onClick); });
  const seen = new Set<string>();

  try {
    return onServiceEvent((event) => {
      const item = classifyChainEvent(event);
      if (item === null) return;
      if (seen.has(item.dedupeKey)) return;
      seen.add(item.dedupeKey);
      // 正在看应用时不弹系统通知（剧内状态条已实时呈现）。
      if (!isHidden()) return;
      void readEnabled().then((enabled) => {
        if (enabled) {
          notify(item.title, item.body, () => { deps.onOpen?.(item.path); });
        }
      });
    });
  } catch {
    // 桥未就绪（测试/极早期）时不订阅；通知是增强能力，不能拖垮外壳。
    return () => undefined;
  }
}
