// @vitest-environment jsdom
/**
 * 向导底栏按段配置：常规段有「上一步 / 下一步」，终态段（成片记录）可不渲染
 * 下一步，只保留回路与说明——成片是流程终点，跨模块出口在页头。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PageFooter } from '../PageKit';

afterEach(cleanup);

describe('PageFooter 向导底栏', () => {
  it('可推进时渲染下一步并响应点击，上一步始终可用', () => {
    const onPrev = vi.fn();
    const onNext = vi.fn();
    render(
      <PageFooter
        canProceed
        proceedHint="已有方案，进入审查"
        nextLabel="审查方案"
        onPrev={onPrev}
        onNext={onNext}
      />,
    );

    const next = screen.getByRole('button', { name: /下一步：审查方案/ });
    expect(next.hasAttribute('disabled')).toBe(false);
    fireEvent.click(next);
    expect(onNext).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /上一步/ }));
    expect(onPrev).toHaveBeenCalledTimes(1);
  });

  it('未满足推进条件时禁用下一步', () => {
    render(
      <PageFooter
        canProceed={false}
        proceedHint="先生成方案"
        lockedHint="先生成方案"
        nextLabel="审查方案"
        onPrev={vi.fn()}
        onNext={vi.fn()}
      />,
    );

    expect(screen.getByRole('button', { name: /下一步：审查方案/ }).hasAttribute('disabled')).toBe(true);
  });

  it('pinned 时吸附滚动容器底部，默认不吸附', () => {
    const { unmount } = render(
      <PageFooter canProceed proceedHint="普通底栏" onPrev={vi.fn()} onNext={vi.fn()} nextLabel="下一步" />,
    );
    expect(screen.getByRole('button', { name: /上一步/ }).parentElement?.style.position).toBe('');
    unmount();

    render(
      <PageFooter pinned canProceed proceedHint="固定底栏" onPrev={vi.fn()} />,
    );
    const footer = screen.getByRole('button', { name: /上一步/ }).parentElement;
    expect(footer?.style.position).toBe('sticky');
    expect(footer?.style.marginTop).toBe('auto');
  });

  it('终态不传 onNext 时不渲染任何下一步，仅保留上一步与说明', () => {
    render(
      <PageFooter
        canProceed
        proceedHint="已完成 3 条成片 · 可在右上角前往成片库"
        onPrev={vi.fn()}
      />,
    );

    expect(screen.queryByRole('button', { name: /下一步/ })).toBeNull();
    expect(screen.getByRole('button', { name: /上一步/ })).toBeTruthy();
    expect(screen.getByText(/已完成 3 条成片/)).toBeTruthy();
  });
});
