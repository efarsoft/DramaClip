/** 概览「待处理」聚合：把制作段两本账里真正卡住的事翻成可点行。
 *
 *  边界（避免和既有区块重复计数）：
 *  - 素材/档案缺口（未分析集、过期档案、梗概失败）仍由 `gapItems` 与「资料缺口」KPI
 *    承担，这里不另算一遍；本模块只看成片导出与方案文案两本账。
 *  - 方案「待改」口径与审查页完全一致：复用 `copyVerdict`（只认 target='copy' 的
 *    服务端审查结论），不在概览重写规则；门禁不可生成（block_reason/状态）由审查页
 *    自身的勾选与提示表达，避免概览数字和列表对不上。
 *  - 任一本账为 null（RPC 失败/未取到）时不产生对应行——宁可不显示，也不伪装成 0。
 */
import type { ExportJob, NarrationPlan } from '@dramaclip/protocol';
import { dramaExportsPath, dramaReviewPath } from '../../app/routes';
import { copyVerdict } from '../narration/planCards';

export type OverviewTodoTone = 'error' | 'warn';

export type OverviewTodoKey = 'failed_exports' | 'copy_issues';

export interface OverviewTodo {
  readonly key: OverviewTodoKey;
  readonly tone: OverviewTodoTone;
  /** 主标题（含数量）。 */
  readonly title: string;
  /** 一行补充说明；不堆错误原文，细节到对应页看。 */
  readonly detail: string;
  /** 点击落点（剧内五段路径）。 */
  readonly path: string;
  readonly count: number;
}

export interface OverviewTodosInput {
  readonly projectId: string;
  readonly exports: readonly ExportJob[] | null;
  readonly plans: readonly NarrationPlan[] | null;
}

/** 失败导出在前（已经产出过失败任务，最该先处理），文案待改在后。 */
export function overviewTodos(input: OverviewTodosInput): OverviewTodo[] {
  const { projectId, exports, plans } = input;
  const todos: OverviewTodo[] = [];

  if (exports !== null) {
    const failedCount = exports.filter(
      (job) => job.project_id === projectId && job.status === 'failed',
    ).length;
    if (failedCount > 0) {
      todos.push({
        key: 'failed_exports',
        tone: 'error',
        count: failedCount,
        title: `${String(failedCount)} 条成片导出失败`,
        detail: '到成片页查看原因并重试；若问题出在文案或取材，回审查修改后再生成。',
        path: dramaExportsPath(projectId),
      });
    }
  }

  if (plans !== null) {
    const issueCount = plans.filter(
      (plan) => plan.project_id === projectId && copyVerdict(plan) === 'issue',
    ).length;
    if (issueCount > 0) {
      todos.push({
        key: 'copy_issues',
        tone: 'warn',
        count: issueCount,
        title: `${String(issueCount)} 条方案文案待改`,
        detail: '体检提示单句过长、导看句未独立等，可在审查页批量重掷或逐条修改。',
        path: dramaReviewPath(projectId),
      });
    }
  }

  return todos;
}
