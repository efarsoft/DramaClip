// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { usePlanReroll } from '../usePlanReroll';

const planVariants = vi.hoisted(() => vi.fn());
const listPlans = vi.hoisted(() => vi.fn());
const status = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  narrationApi: {
    planVariants: (...args: unknown[]): unknown => planVariants(...args),
    listPlans: (...args: unknown[]): unknown => listPlans(...args),
  },
  analysisApi: { status: (...args: unknown[]): unknown => status(...args) },
}));

beforeEach(() => {
  planVariants.mockReset();
  listPlans.mockReset();
  status.mockReset();
});

it('坏方案缺 plan_data 时仍可重掷，并默认按拉新目标排除原方案', async () => {
  planVariants.mockResolvedValue({ job_id: 'job-2', k: 1, batch_id: 'job-2' });
  status.mockResolvedValue({ status: 'completed', progress: 100, message: '完成', error: '' });
  listPlans.mockResolvedValue([]);
  const setPlanning = vi.fn();
  const setError = vi.fn();
  const setFailDetail = vi.fn();
  const setStageText = vi.fn();
  const setPlans = vi.fn();
  const jobIdRef = { current: null as string | null };
  const broken: NarrationPlan = {
    id: 'broken',
    project_id: 'proj',
    narration_mode: 'full_narration',
    episode_ids: ['ep1'],
    plan_data: {} as NarrationPlan['plan_data'],
    status: 'ready',
    created_at: 0,
    block_reason: '方案数据损坏',
  };
  const { result } = renderHook(() => usePlanReroll({
    projectId: 'proj',
    busyRef: { current: false },
    jobIdRef,
    setPlanning,
    setError,
    setFailDetail,
    setStageText,
    setPlans,
  }));

  await act(async () => {
    await result.current(broken);
  });

  expect(planVariants).toHaveBeenCalledWith(
    'proj',
    ['full_narration'],
    1,
    ['broken'],
    ['pull_new'],
    { episodeIds: ['ep1'] },
  );
  expect(setError).toHaveBeenCalledWith('');
  expect(setError.mock.calls.every(([reason]) => reason === '')).toBe(true);
  expect(jobIdRef.current).toBeNull();
});
