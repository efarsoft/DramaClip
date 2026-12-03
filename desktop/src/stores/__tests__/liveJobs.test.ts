/** 任务事件订阅：jobs.changed 整行 upsert，progress.update 只 patch 已有行；
 *  事件乱序与坏载荷都不能把任务账弄脏。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';

const { captured } = vi.hoisted(() => ({
  captured: [] as ((event: unknown) => void)[],
}));

vi.mock('../../services/client', () => ({
  onServiceEvent: (callback: (event: unknown) => void) => {
    captured.push(callback);
    return (): void => undefined;
  },
}));

import { subscribeLiveJobs, useJobsStore } from '../jobs';

interface NotificationEvent {
  readonly type: 'notification';
  readonly method: string;
  readonly params: Record<string, unknown>;
}

function emit(event: NotificationEvent): void {
  for (const callback of captured) callback(event);
}

function job(overrides: Partial<JobInfo> = {}): JobInfo {
  return {
    id: 'job-1',
    type: 'export',
    ref_id: 'p1',
    status: 'running',
    progress: 10,
    label: '转写中',
    error: null,
    created_at: 100,
    updated_at: 110,
    ...overrides,
  };
}

describe('任务事件订阅', () => {
  let unsubscribe: () => void;

  beforeEach(() => {
    captured.length = 0;
    useJobsStore.setState({
      jobs: [],
      available: false,
      error: null,
      serverTimeMs: null,
      drawerOpen: false,
      fast: 0,
    });
    unsubscribe = subscribeLiveJobs();
  });

  afterEach(() => {
    unsubscribe();
  });

  it('jobs.changed：整行 upsert，同一任务不重复，旧事件不回滚新状态', () => {
    const running = job();
    emit({ type: 'notification', method: 'jobs.changed', params: { job: running } });
    expect(useJobsStore.getState().jobs).toEqual([running]);
    expect(useJobsStore.getState().available).toBe(true);

    const completed = job({ status: 'completed', progress: 100, updated_at: 120 });
    emit({ type: 'notification', method: 'jobs.changed', params: { job: completed } });
    expect(useJobsStore.getState().jobs).toEqual([completed]);

    emit({
      type: 'notification',
      method: 'jobs.changed',
      params: { job: job({ status: 'running', progress: 20, updated_at: 105 }) },
    });
    expect(useJobsStore.getState().jobs[0]?.status).toBe('completed');
  });

  it('progress.update：只 patch 已有行，不凭进度新建任务', () => {
    useJobsStore.getState().setSnapshot([job()], 999);
    emit({
      type: 'notification',
      method: 'progress.update',
      params: { job_id: 'job-1', percent: 55.5, message: '第 2 集转写中' },
    });
    expect(useJobsStore.getState().jobs[0]?.progress).toBe(55.5);
    expect(useJobsStore.getState().jobs[0]?.label).toBe('第 2 集转写中');

    emit({
      type: 'notification',
      method: 'progress.update',
      params: { job_id: 'not-in-list', percent: 80, message: '幽灵任务' },
    });
    expect(useJobsStore.getState().jobs).toHaveLength(1);
  });

  it('坏载荷不入账：缺 id / 未知状态 / 非数字进度都丢掉', () => {
    for (const bad of [
      { id: 'x', type: 'export', status: 'bogus', progress: 1, created_at: 1, updated_at: 1 },
      { type: 'export', status: 'running', progress: 1, created_at: 1, updated_at: 1 },
      { id: 'x', type: 'export', status: 'running', progress: '1', created_at: 1, updated_at: 1 },
    ]) {
      emit({ type: 'notification', method: 'jobs.changed', params: { job: bad } });
    }
    expect(useJobsStore.getState().jobs).toEqual([]);
  });

  it('清空记录成功：终态行立刻摘掉，在跑/排队不动', () => {
    useJobsStore.getState().setSnapshot(
      [
        job({ id: 'running', status: 'running' }),
        job({ id: 'pending', status: 'pending' }),
        job({ id: 'failed', status: 'failed' }),
        job({ id: 'done', status: 'completed' }),
      ],
      999,
    );
    useJobsStore.getState().removeFinished();
    expect(useJobsStore.getState().jobs.map((item) => item.id)).toEqual(['running', 'pending']);
  });

  it('jobs.cleared：他端清空终态行时本地同步摘掉，在跑/排队不动', () => {
    useJobsStore.getState().setSnapshot(
      [
        job({ id: 'running', status: 'running' }),
        job({ id: 'pending', status: 'pending' }),
        job({ id: 'done', status: 'completed' }),
      ],
      999,
    );
    emit({ type: 'notification', method: 'jobs.cleared', params: { deleted: 1 } });
    expect(useJobsStore.getState().jobs.map((item) => item.id)).toEqual(['running', 'pending']);
  });
});
