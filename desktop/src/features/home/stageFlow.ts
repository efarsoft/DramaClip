/** 工作台行内四步流（分析→规划→审查→成片）：2026-12 首页设计稿的行结构。
 *
 * 与全局四阶段（stageState.ts 的 进素材→分析→规划→出片）刻意分词汇：
 * 设计稿把「进素材」收进 meta（N 集 · 已分析 M 集），把「规划之后、渲染之前」
 * 拆成独立的「审查」步——审查完成与否用成品/渲染硬证据判定，不引入新的
 * plan 状态字。全局 stageState 不动：剧库卡、剧空间五段式仍用旧词汇；本文件
 * 只服务工作台矩阵与 Hero（分歧依据：2026-12 首页设计稿取代卷三图 1 于工作台）。
 */
import type { StageMap } from '../stages/stageState';

export type FlowKey = 'analysis' | 'planning' | 'review' | 'film';
export type FlowState = 'done' | 'current' | 'idle';

export interface FlowStep {
  readonly key: FlowKey;
  readonly state: FlowState;
  /** 第 4 步在渲染时叫「渲染」，其余固定。 */
  readonly label: string;
}

const FLOW_ORDER: readonly { key: FlowKey; label: string }[] = [
  { key: 'analysis', label: '分析' },
  { key: 'planning', label: '规划' },
  { key: 'review', label: '审查' },
  { key: 'film', label: '成片' },
];

/** 三态化：全局阶段的 active/unknown/stale 在行内只保留 done 的硬证据与当前焦点。
 *  unknown（账缺）不装知道——步子画灰圈（idle），真相交给 block-note 与 hover。 */
function toFlowState(state: StageMap[keyof StageMap]): FlowState {
  if (state === 'done') return 'done';
  if (state === 'active') return 'current';
  return 'idle';
}

/** 审查步的判则：方案有了没提交（规划完成、无成品、无渲染在跑）→ current；
 *  渲染在跑或有成品 = 审查已发生 → done。 */
function reviewState(stages: StageMap, workCount: number): FlowState {
  if (stages.export === 'active' || workCount > 0) return 'done';
  return stages.planning === 'done' ? 'current' : 'idle';
}

export function stageFlowOf(stages: StageMap, workCount: number): readonly FlowStep[] {
  const filmCurrent = stages.export === 'active';
  const filmState: FlowState = filmCurrent ? 'current' : workCount > 0 ? 'done' : 'idle';
  return FLOW_ORDER.map(({ key, label }) => {
    if (key === 'review') return { key, state: reviewState(stages, workCount), label };
    if (key === 'film') return { key, state: filmState, label: filmCurrent ? '渲染' : label };
    return { key, state: toFlowState(stages[key]), label };
  });
}
