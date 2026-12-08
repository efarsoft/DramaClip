// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PlanQueue } from '../PlanQueue';

afterEach(() => {
  cleanup();
});

it('坏方案在规划队列明确显示不可渲染，列表不炸', () => {
  const broken: NarrationPlan = {
    id: 'broken',
    project_id: 'proj',
    narration_mode: 'full_narration',
    episode_ids: ['ep1'],
    plan_data: {} as NarrationPlan['plan_data'],
    status: 'ready',
    created_at: 0,
    angle: '坏角度',
    block_reason: '方案数据损坏',
    batch_id: 'job-1',
  };
  const batch = {
    planning: false,
    percent: 100,
    stageText: '',
    plans: [broken],
    failDetail: '',
    batchId: 'job-1',
    spec: null,
    error: '',
    run: vi.fn(),
    rerollOne: vi.fn(() => Promise.resolve()),
    rerollMany: vi.fn(() => Promise.resolve()),
    cancel: vi.fn(),
  };

  render(<PlanQueue batch={batch} />);

  expect(screen.getByText('方案数据损坏')).not.toBeNull();
  expect(screen.getByText('不可渲染')).not.toBeNull();
});
