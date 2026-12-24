// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { GlobalPauseNotice } from '../GlobalPauseNotice';

beforeAll(() => {
  class NoResizeObserver {
    observe(): void {
      // 浮层尺寸由真实浏览器负责
    }
    unobserve(): void {
      // 同上
    }
    disconnect(): void {
      // 同上
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

afterEach(() => {
  cleanup();
});

it('说明在途作业与待处理事项边界，并提供去设置恢复入口', () => {
  const onOpenSettings = vi.fn();
  render(<GlobalPauseNotice onOpenSettings={onOpenSettings} />);

  expect(screen.getByTestId('global-pause-notice')).toBeTruthy();
  expect(screen.getByText(/已开启全局暂停/)).toBeTruthy();
  expect(screen.getByText(/已经在执行的作业会跑完/)).toBeTruthy();
  expect(screen.getByText(/待处理事项仍需手动处理/)).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: /去设置恢复/ }));
  expect(onOpenSettings).toHaveBeenCalledTimes(1);
});
