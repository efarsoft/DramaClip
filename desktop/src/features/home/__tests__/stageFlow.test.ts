/** 工作台四步流（分析→规划→审查→成片）派生：设计稿行结构的本地词汇。
 * 判则要钉住的边界：审查步用成品/渲染硬证据、渲染时第 4 步改叫「渲染」、
 * 账缺（unknown/stale）不装知道。 */
import { describe, expect, it } from 'vitest';
import type { StageMap } from '../../stages/stageState';
import { stageFlowOf } from '../stageFlow';

function stages(over: Partial<StageMap> = {}): StageMap {
  return { intake: 'done', analysis: 'idle', planning: 'idle', export: 'idle', ...over };
}

function states(flow: ReturnType<typeof stageFlowOf>): string[] {
  return flow.map((step) => step.state);
}

describe('stageFlowOf', () => {
  it('全新剧：还没有在跑的事，四步全 idle（下一步交给卡点句与行动按钮说）', () => {
    const flow = stageFlowOf(stages(), 0);
    expect(states(flow)).toEqual(['idle', 'idle', 'idle', 'idle']);
    expect(flow.map((step) => step.label)).toEqual(['分析', '规划', '审查', '成片']);
  });

  it('分析在跑：分析步亮 current', () => {
    const flow = stageFlowOf(stages({ analysis: 'active' }), 0);
    expect(states(flow)).toEqual(['current', 'idle', 'idle', 'idle']);
  });

  it('分析完成、方案在写：规划步亮 current', () => {
    const flow = stageFlowOf(stages({ analysis: 'done', planning: 'active' }), 0);
    expect(states(flow)).toEqual(['done', 'current', 'idle', 'idle']);
  });

  it('规划完成、无成品、无渲染：审查 current——这是设计稿「去审查」的行', () => {
    const flow = stageFlowOf(stages({ analysis: 'done', planning: 'done' }), 0);
    expect(states(flow)).toEqual(['done', 'done', 'current', 'idle']);
  });

  it('渲染在跑：审查 done、第 4 步 current 且改叫「渲染」', () => {
    const flow = stageFlowOf(stages({ analysis: 'done', planning: 'done', export: 'active' }), 0);
    expect(states(flow)).toEqual(['done', 'done', 'done', 'current']);
    expect(flow[3]?.label).toBe('渲染');
  });

  it('有成品且不在渲染：四步全 done', () => {
    const flow = stageFlowOf(stages({ analysis: 'done', planning: 'done', export: 'done' }), 2);
    expect(states(flow)).toEqual(['done', 'done', 'done', 'done']);
    expect(flow[3]?.label).toBe('成片');
  });

  it('账缺（unknown/stale）不装知道：一律 idle，不点假 done', () => {
    const flow = stageFlowOf(stages({ analysis: 'unknown', planning: 'stale' }), 0);
    expect(states(flow)).toEqual(['idle', 'idle', 'idle', 'idle']);
  });
});
