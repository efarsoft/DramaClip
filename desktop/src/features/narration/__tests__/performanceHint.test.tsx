// @vitest-environment jsdom
/** 本剧历史回流建议：有足够回流样本才显示；样本不足/无数据不出现（不打扰）。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PerformanceHint } from '@dramaclip/protocol';
import { ModePicker } from '../ModePicker';
import type { PlanBatch } from '../usePlanBatch';

const idleBatch: PlanBatch = {
  planning: false,
  percent: 0,
  stageText: '',
  plans: [],
  error: '',
  failDetail: '',
  batchId: null,
  spec: null,
  run: vi.fn(() => Promise.resolve()),
  rerollOne: vi.fn(() => Promise.resolve()),
  rerollMany: vi.fn(() => Promise.resolve()),
  cancel: vi.fn(() => Promise.resolve()),
};

function hint(over: Partial<PerformanceHint> = {}): PerformanceHint {
  return {
    sufficient: true,
    samples: 12,
    min_samples: 3,
    best_mode: { value: 'full_narration', label: '剧情解说', n: 5, median_retention_pct: 41.2 },
    best_arc: { value: 'revenge_ledger', label: '复仇清算', n: 4, median_retention_pct: 38.0 },
    lines: ['剧情解说 中位完播 41.2%（n=5）最高', '母题「复仇清算」 中位完播 38.0%（n=4）最高'],
    note: '只作参考、不自动调权；样本少时以人判断为准',
    ...over,
  };
}

function renderPicker(performanceHint: PerformanceHint | null): void {
  render(
    <ModePicker
      batch={idleBatch}
      modes={['full_narration']}
      k={3}
      promoTasks={['pull_new']}
      performanceHint={performanceHint}
      onChangePromoTasks={() => undefined}
      onGenerate={() => undefined}
      onToggleMode={() => undefined}
      onSelectAll={() => undefined}
      onKChange={() => undefined}
    />,
  );
}

describe('本剧历史回流建议行', () => {
  afterEach(cleanup);

  it('样本足够 → 显示「本剧历史」与两句建议', () => {
    renderPicker(hint());
    expect(screen.getByText('本剧历史')).toBeTruthy();
    expect(screen.getByText(/剧情解说 中位完播 41.2%/)).toBeTruthy();
    expect(screen.getByText(/母题「复仇清算」/)).toBeTruthy();
  });

  it('样本不足 → 不显示（不打扰）', () => {
    renderPicker(hint({ sufficient: false, lines: [], best_mode: null, best_arc: null }));
    expect(screen.queryByText('本剧历史')).toBeNull();
  });

  it('没有数据（null）→ 不显示', () => {
    renderPicker(null);
    expect(screen.queryByText('本剧历史')).toBeNull();
  });
});
