/** 概览待处理聚合：账缺席不伪装 0、失败只数 failed、文案口径复用 copyVerdict。 */
import { describe, expect, it } from 'vitest';
import type { ExportJob, NarrationPlan, PlanDefect } from '@dramaclip/protocol';
import { dramaExportsPath, dramaReviewPath } from '../../../app/routes';
import { overviewTodos } from '../overviewTodos';

function exportJob(over: Partial<ExportJob>): ExportJob {
  return {
    id: 'e1',
    project_id: 'p1',
    status: 'completed',
    progress: 100,
    created_at: 0,
    ...over,
  };
}

function defect(target: PlanDefect['target'], ruleId: string): PlanDefect {
  return { target, rule_id: ruleId, layer: 'copy', severity: 'soft', message: '提示' };
}

function plan(over: Partial<NarrationPlan>): NarrationPlan {
  return {
    id: 'pl1',
    project_id: 'p1',
    narration_mode: 'cross_narration',
    episode_ids: [],
    plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [] },
    status: 'ready',
    created_at: 0,
    ...over,
  };
}

describe('overviewTodos', () => {
  it('两本账都缺席时不产生待办（不把取不到伪装成 0）', () => {
    expect(overviewTodos({ projectId: 'p1', exports: null, plans: null })).toEqual([]);
  });

  it('失败行只数 failed，并落到成片页', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [
        exportJob({ id: 'a', status: 'failed' }),
        exportJob({ id: 'b', status: 'failed' }),
        exportJob({ id: 'c', status: 'completed' }),
        exportJob({ id: 'd', status: 'cancelled' }),
      ],
      plans: [],
    });
    expect(todos).toHaveLength(1);
    const first = todos[0];
    expect(first?.key).toBe('failed_exports');
    expect(first?.tone).toBe('error');
    expect(first?.count).toBe(2);
    expect(first?.path).toBe(dramaExportsPath('p1'));
  });

  it('文案待改只认 copy 层缺陷，script/mode 缺陷与无缺陷不计', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [],
      plans: [
        plan({ id: 'copy-bad', defects: [defect('copy', 'COPY_SENTENCE_LENGTH')] }),
        plan({ id: 'script-bad', defects: [defect('script', 'SCRIPT_X')] }),
        plan({ id: 'clean' }),
      ],
    });
    expect(todos).toHaveLength(1);
    const item = todos[0];
    expect(item?.key).toBe('copy_issues');
    expect(item?.tone).toBe('warn');
    expect(item?.count).toBe(1);
    expect(item?.path).toBe(dramaReviewPath('p1'));
  });

  it('失败排在文案待改之前', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [exportJob({ status: 'failed' })],
      plans: [plan({ defects: [defect('copy', 'COPY_X')] })],
    });
    expect(todos.map((t) => t.key)).toEqual(['failed_exports', 'copy_issues']);
  });

  it('过滤其它项目的任务与方案', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [exportJob({ project_id: 'other', status: 'failed' })],
      plans: [plan({ project_id: 'other', defects: [defect('copy', 'COPY_X')] })],
    });
    expect(todos).toEqual([]);
  });

  it('一本账缺席不影响另一本账出待办', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [exportJob({ status: 'failed' })],
      plans: null,
    });
    expect(todos.map((t) => t.key)).toEqual(['failed_exports']);
  });

  it('没有失败和待改时返回空数组', () => {
    const todos = overviewTodos({
      projectId: 'p1',
      exports: [exportJob({ status: 'completed' })],
      plans: [plan({ defects: [defect('script', 'SCRIPT_X')] })],
    });
    expect(todos).toEqual([]);
  });
});
