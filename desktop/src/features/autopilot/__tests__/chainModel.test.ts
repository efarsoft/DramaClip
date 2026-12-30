import { describe, expect, it } from 'vitest';
import {
  chainControls,
  describeChain,
  isRunnableChain,
  parseSwitchValue,
  selectActiveChain,
  selectAutopilotChain,
  waitingPlanId,
  waitingReasonAction,
  type ProductionChain,
} from '../chainModel';

function chain(overrides: Partial<ProductionChain> = {}): ProductionChain {
  return {
    id: 'c1',
    project_id: 'p1',
    trigger_source: 'manual',
    status: 'running',
    stage: '',
    settings: {},
    scope: {},
    totals: {},
    waiting: [],
    stop_reason: '',
    version: 0,
    created_at: 1,
    updated_at: 1,
    ...overrides,
  };
}

describe('selectActiveChain', () => {
  it('返回倒序列表中第一条非终态链，跳过 done/cancelled 历史', () => {
    const active = chain({ id: 'active', status: 'paused' });
    const rows = [
      chain({ id: 'done', status: 'done' }),
      active,
      chain({ id: 'old', status: 'cancelled' }),
    ];
    expect(selectActiveChain(rows)?.id).toBe('active');
  });

  it('全部终态或空列表返回 null', () => {
    expect(selectActiveChain([chain({ status: 'done' })])).toBeNull();
    expect(selectActiveChain([])).toBeNull();
    expect(selectActiveChain(null)).toBeNull();
  });
});

describe('selectAutopilotChain', () => {
  it('活跃链优先于更早的致命链', () => {
    const running = chain({ id: 'run', status: 'running' });
    const rows = [
      running,
      chain({ id: 'fatal-old', status: 'failed_fatal' }),
    ];
    expect(selectAutopilotChain(rows)?.id).toBe('run');
  });

  it('没有活跃链时召回最新致命终态；done/cancelled 不常驻', () => {
    const fatal = chain({ id: 'fatal', status: 'failed_fatal' });
    const rows = [
      chain({ id: 'done', status: 'done' }),
      fatal,
      chain({ id: 'cancel', status: 'cancelled' }),
    ];
    expect(selectAutopilotChain(rows)?.id).toBe('fatal');
    expect(selectAutopilotChain([chain({ status: 'done' })])).toBeNull();
    expect(selectAutopilotChain(null)).toBeNull();
  });
});

describe('waitingPlanId', () => {
  it('仅非空 plan_id 可深链', () => {
    expect(waitingPlanId({ reason_code: 'x', message: 'm', plan_id: 'p1' })).toBe('p1');
    expect(waitingPlanId({ reason_code: 'x', message: 'm', plan_id: '' })).toBeNull();
    expect(waitingPlanId({ reason_code: 'x', message: 'm' })).toBeNull();
  });
});

describe('waitingReasonAction', () => {
  it('引擎/预算/取材/规划原因映射到对应处理入口', () => {
    expect(waitingReasonAction({ reason_code: 'asr_unavailable', message: '' })?.kind).toBe('asrEngine');
    expect(waitingReasonAction({ reason_code: 'voice_unavailable', message: '' })?.kind).toBe('ttsEngine');
    expect(waitingReasonAction({ reason_code: 'export_budget_cap', message: '' })?.kind).toBe('autopilotBudget');
    expect(waitingReasonAction({ reason_code: 'plan_defaults_missing', message: '' })?.kind).toBe('planning');
    expect(waitingReasonAction({ reason_code: 'no_analyzed_episode', message: '' })?.kind).toBe('analysis');
    expect(waitingReasonAction({ reason_code: 'analysis_failed', message: '' })?.kind).toBe('analysis');
    expect(waitingReasonAction({ reason_code: 'selfcheck_failed', message: '' })?.kind).toBe('works');
  });

  it('熔断/致命/取消等聚合口径不臆造单一跳转', () => {
    for (const code of ['failure_circuit', 'fatal_error', 'render_all_cancelled', 'render_empty', 'plan_failed']) {
      expect(waitingReasonAction({ reason_code: code, message: '' })).toBeNull();
    }
  });
});

describe('describeChain', () => {
  it('按阶段给进行中文案', () => {
    expect(describeChain(chain({ status: 'running', stage: 'analyzing' })).title).toBe('自动分析中');
    expect(describeChain(chain({ status: 'running', stage: 'planning' })).title).toBe('规划方案中');
    expect(describeChain(chain({ status: 'running', stage: 'exporting' })).title).toBe('自动出片中');
    expect(describeChain(chain({ status: 'running', stage: 'rendering' })).title).toBe('渲染成片中');
  });

  it('等待人工时显示待处理项数，暂停/完成/致命/终止各有终态文案与色调', () => {
    const waiting = chain({
      status: 'waiting_human',
      waiting: [
        { reason_code: 'voice_unavailable', message: '缺音色' },
        { reason_code: 'export_budget_cap', message: '到上限' },
      ],
    });
    const waitingView = describeChain(waiting);
    expect(waitingView.title).toBe('待你处理 2 项后继续');
    expect(waitingView.tone).toBe('warning');

    expect(describeChain(chain({ status: 'paused' })).title).toBe('自动出片已暂停');
    expect(describeChain(chain({ status: 'done' })).tone).toBe('success');
    expect(describeChain(chain({ status: 'failed_fatal' })).tone).toBe('error');
    expect(describeChain(chain({ status: 'cancelled' })).title).toBe('自动出片已终止');
  });

  it('渲染阶段只在有真实计数时给明细，不编在途数字', () => {
    const withCounts = describeChain(
      chain({
        status: 'running',
        stage: 'rendering',
        totals: { rendered_completed: 5, render_failed: 1 },
      }),
    );
    expect(withCounts.detail).toBe('已成片 5 · 失败 1');

    const empty = describeChain(chain({ status: 'running', stage: 'rendering' }));
    expect(empty.detail).toBeNull();
  });

  it('导出阶段汇总已提交/跳过/未准入', () => {
    const view = describeChain(
      chain({
        status: 'running',
        stage: 'exporting',
        totals: { submitted: 8, skipped: 2, rejected: 1 },
      }),
    );
    expect(view.detail).toBe('已提交 8 · 跳过 2 · 未准入 1');
  });
});

describe('chainControls', () => {
  it('进行中可暂停/终止，不可继续', () => {
    expect(chainControls(chain({ status: 'running' }))).toEqual({
      canPause: true,
      canResume: false,
      canCancel: true,
    });
  });

  it('暂停与待人工可继续；待人工不提供暂停', () => {
    expect(chainControls(chain({ status: 'paused' })).canResume).toBe(true);
    const waiting = chainControls(chain({ status: 'waiting_human' }));
    expect(waiting.canResume).toBe(true);
    expect(waiting.canPause).toBe(false);
  });

  it('终态无任何操作', () => {
    for (const status of ['done', 'failed_fatal', 'cancelled'] as const) {
      expect(chainControls(chain({ status }))).toEqual({
        canPause: false,
        canResume: false,
        canCancel: false,
      });
    }
  });
});

describe('全局暂停闸可见口径', () => {
  it('只有 enrolled/running 是会被后台推进、受暂停闸门控的状态', () => {
    expect(isRunnableChain(chain({ status: 'enrolled' }))).toBe(true);
    expect(isRunnableChain(chain({ status: 'running' }))).toBe(true);
    for (const status of ['waiting_human', 'paused', 'done', 'failed_fatal', 'cancelled'] as const) {
      expect(isRunnableChain(chain({ status }))).toBe(false);
    }
  });

  it('开关值对齐后端真值集，缺键与脏值按关闭', () => {
    for (const on of ['1', 'true', 'TRUE', 'on', ' yes ', true]) {
      expect(parseSwitchValue(on)).toBe(true);
    }
    for (const off of ['0', 'false', 'off', 'no', '', 'maybe', null, undefined, 1]) {
      expect(parseSwitchValue(off)).toBe(false);
    }
  });
});
