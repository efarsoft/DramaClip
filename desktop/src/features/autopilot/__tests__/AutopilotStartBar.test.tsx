// @vitest-environment jsdom
/**
 * 无链启动条：首次开启走授权弹窗并记住每批上限；已授权项目一键直启；
 * 启动失败错误可见。授权存储复用自动导出同一项目偏好。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, beforeAll, expect, it, vi } from 'vitest';
import { AutopilotStartBar } from '../AutopilotStartBar';

const GRANT_KEY = 'dramaclip.auto-export.granted.p1';
const CAP_KEY = 'dramaclip.auto-export.cap.p1';

beforeAll(() => {
  class NoResizeObserver {
    observe(): void {
      // 尺寸变化由真浏览器管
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

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderBar(props: Partial<Parameters<typeof AutopilotStartBar>[0]> = {}) {
  const onStart = vi.fn().mockResolvedValue(true);
  const onDismissError = vi.fn();
  render(
    <AutopilotStartBar
      projectId="p1"
      starting={false}
      startError=""
      onStart={onStart}
      onDismissError={onDismissError}
      {...props}
    />,
  );
  return { onStart, onDismissError };
}

it('首次开启先授权，确认后按默认上限启动并记住授权', () => {
  const { onStart } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));
  expect(screen.getByRole('dialog')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '同意并开始' }));

  expect(onStart).toHaveBeenCalledWith(3);
  expect(window.localStorage.getItem(GRANT_KEY)).toBe('1');
  expect(window.localStorage.getItem(CAP_KEY)).toBe('3');
});

it('已授权项目点击后直接启动，不再弹授权框', () => {
  window.localStorage.setItem(GRANT_KEY, '1');
  window.localStorage.setItem(CAP_KEY, '5');
  const { onStart } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));

  expect(onStart).toHaveBeenCalledWith(5);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('展示启动失败错误，不吞掉后端冲突信息', () => {
  renderBar({ startError: '开启自动出片失败：该项目已有进行中的自动链' });

  expect(screen.getByText(/已有进行中的自动链/)).toBeTruthy();
});
