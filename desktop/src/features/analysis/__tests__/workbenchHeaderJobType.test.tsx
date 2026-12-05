// @vitest-environment jsdom
/**
 * 头部「在跑」语义必须区分预筛与精转（业主实测立案）：43 集预筛要十几分钟、不转写
 * 一个字，写成「分析中」会被读成「自动全量分析上限失效、43 集全进了精转」。
 */
import { cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { WorkbenchHeader } from '../WorkbenchHeader';

afterEach(cleanup);

function renderHeader(jobType: string | undefined, jobMessage?: string): HTMLElement {
  const { container } = render(
    <MemoryRouter>
      <WorkbenchHeader
        project={null}
        total={43}
        doneCount={0}
        running
        progressPercent={16.3}
        jobType={jobType}
        jobMessage={jobMessage}
        selectedCount={15}
        canStart={false}
        tier="all"
        onTierChange={vi.fn()}
        onBatchAnalyze={vi.fn()}
        onRetranscribe={vi.fn()}
        onCancel={vi.fn()}
        onExportTranscripts={vi.fn()}
      />
    </MemoryRouter>,
  );
  return container;
}

it('预筛作业：写「预筛中」并把 7/43 的分母带上，取消按钮写「取消预筛」', () => {
  const container = renderHeader('prescreen', '预筛 7/43 · 第8集');
  expect(container.textContent).toContain('预筛中 16%');
  expect(container.textContent).toContain('预筛 7/43');
  expect(container.textContent).toContain('取消预筛');
  expect(container.textContent).not.toContain('取消分析');
});

it('精转作业：仍是「分析中 / 取消分析」——不许把两种作业混成一个词', () => {
  const container = renderHeader('analysis', '第3集 转写中');
  expect(container.textContent).toContain('分析中 16%');
  expect(container.textContent).toContain('取消分析');
  expect(container.textContent).not.toContain('预筛中');
});
