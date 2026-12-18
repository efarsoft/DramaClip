/** 提示词页的分组与过滤：纯函数，界面只负责画。
 *
 * 分组依据是协议字段 `stage`（服务端 `llm_prompts.STAGES` 一处维护），**不按 key 硬编码**：
 * 硬编码就是第二处真相，登记表加到第 12 条时必然分叉。组序取服务端给的先后顺序，
 * 认不出的阶段（老服务不返回、或将来新加未升级前端）一律落到末尾「其他」。
 */
import type { PromptInfo } from '@dramaclip/protocol';

export const OTHER_STAGE = 'other';

const STAGE_LABELS: Readonly<Record<string, string>> = {
  analysis: '分析',
  angles: '选题',
  writing: '成稿',
  publish: '包装',
  review: '质检',
};

const OTHER_LABEL = '其他';

export interface PromptGroup {
  readonly stage: string;
  readonly label: string;
  readonly items: readonly PromptInfo[];
}

export function stageLabel(stage: string | undefined): string {
  return (stage === undefined ? undefined : STAGE_LABELS[stage]) ?? OTHER_LABEL;
}

/** 按 `stage` 分组，组序 = 首现顺序，「其他」永远在末尾。 */
export function groupPrompts(items: readonly PromptInfo[]): PromptGroup[] {
  const order: string[] = [];
  const buckets = new Map<string, PromptInfo[]>();
  for (const item of items) {
    const stage = item.stage !== undefined && STAGE_LABELS[item.stage] !== undefined ? item.stage : OTHER_STAGE;
    const bucket = buckets.get(stage);
    if (bucket === undefined) {
      buckets.set(stage, [item]);
      if (stage !== OTHER_STAGE) order.push(stage);
      continue;
    }
    bucket.push(item);
  }
  const groups: PromptGroup[] = order.map((stage) => ({
    stage,
    label: stageLabel(stage),
    items: buckets.get(stage) ?? [],
  }));
  const other = buckets.get(OTHER_STAGE);
  if (other !== undefined) groups.push({ stage: OTHER_STAGE, label: OTHER_LABEL, items: other });
  return groups;
}

/** 本地过滤：标题 / 说明 / 键 / 正文（当前值与内置默认）命中，任一即留；不触发 RPC。 */
export function filterPrompts(
  items: readonly PromptInfo[],
  query: string,
  onlyChanged: boolean,
): PromptInfo[] {
  const needle = query.trim().toLowerCase();
  return items.filter((item) => {
    if (onlyChanged && !item.overridden) return false;
    if (needle === '') return true;
    return [item.title, item.description, item.key, item.current, item.default]
      .some((field) => field.toLowerCase().includes(needle));
  });
}
