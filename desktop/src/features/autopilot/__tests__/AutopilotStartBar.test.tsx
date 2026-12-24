// @vitest-environment jsdom
/**
 * 无链启动条：首次开启走授权弹窗并记住每批上限与规划规模；已授权项目一键直启；
 * 启动失败错误可见。授权存储复用自动导出同一项目偏好。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, beforeAll, expect, it, vi } from 'vitest';
import { AutopilotStartBar } from '../AutopilotStartBar';
import type { PlanScope } from '../planScopePrefs';

const settingsMocks = vi.hoisted(() => ({ update: vi.fn() }));

vi.mock('../../../services/client', () => ({
  settingsApi: { update: settingsMocks.update },
  modesApi: { list: vi.fn() },
}));

const GRANT_KEY = 'dramaclip.auto-export.granted.p1';
const CAP_KEY = 'dramaclip.auto-export.cap.p1';
const PLAN_KEY = 'dramaclip.autopilot.plan.p1';

const DEFAULT_PLAN = { modes: ['dialogue_narration'], k: 1 };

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
  settingsMocks.update.mockResolvedValue({ ok: true });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderBar(props: Partial<Parameters<typeof AutopilotStartBar>[0]> = {}) {
  const starts: { cap: number; plan: PlanScope }[] = [];
  const onStart = vi.fn((batchCap: number, plan: PlanScope) => {
    starts.push({ cap: batchCap, plan });
    return Promise.resolve(true);
  });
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
  return { onStart, starts, onDismissError };
}

it('首次开启先授权，确认后按默认上限与规划规模启动并记住', () => {
  const { onStart } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));
  expect(screen.getByRole('dialog')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '同意并开始' }));

  expect(onStart).toHaveBeenCalledWith(3, DEFAULT_PLAN);
  expect(window.localStorage.getItem(GRANT_KEY)).toBe('1');
  expect(window.localStorage.getItem(CAP_KEY)).toBe('3');
  expect(JSON.parse(window.localStorage.getItem(PLAN_KEY) ?? '{}')).toEqual(DEFAULT_PLAN);
  expect(settingsMocks.update).not.toHaveBeenCalled();
});

it('勾选同步为新剧默认后，把规划规模写入全局自动档', () => {
  const { starts } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));
  fireEvent.click(screen.getByText(/同时作为以后导入新剧的默认规模/));
  fireEvent.click(screen.getByRole('button', { name: '同意并开始' }));

  expect(starts).toHaveLength(1);
  expect(settingsMocks.update).toHaveBeenCalledWith({
    'autopilot.default_plan_enabled': 'true',
    'autopilot.default_plan_modes': 'dialogue_narration',
    'autopilot.default_plan_k': '1',
  });
});

it('可追加规划模式，确认后随启动参数提交并持久化', () => {
  const { starts } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));
  fireEvent.click(screen.getByText('交叉解说'));
  fireEvent.click(screen.getByRole('button', { name: '同意并开始' }));

  expect(starts).toHaveLength(1);
  const first = starts[0];
  if (!first) throw new Error('应已触发一次启动');
  expect(first.cap).toBe(3);
  expect(first.plan.k).toBe(1);
  expect([...first.plan.modes].sort()).toEqual(
    ['cross_narration', 'dialogue_narration'].sort(),
  );

  const stored = JSON.parse(window.localStorage.getItem(PLAN_KEY) ?? '{}') as PlanScope;
  expect(stored.k).toBe(1);
  expect([...stored.modes].sort()).toEqual(
    ['cross_narration', 'dialogue_narration'].sort(),
  );
});

it('取消全部模式后禁止确认，避免空规划提交', () => {
  renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));
  fireEvent.click(screen.getByText('剧情解说'));

  expect(
    screen.getByRole('button', { name: '同意并开始' }).getAttribute('disabled'),
  ).not.toBeNull();
});

it('已授权项目点击后直接启动，不再弹授权框', () => {
  window.localStorage.setItem(GRANT_KEY, '1');
  window.localStorage.setItem(CAP_KEY, '5');
  const { onStart } = renderBar();

  fireEvent.click(screen.getByRole('button', { name: /开\s*启/ }));

  expect(onStart).toHaveBeenCalledWith(5, DEFAULT_PLAN);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('展示启动失败错误，不吞掉后端冲突信息', () => {
  renderBar({ startError: '开启自动出片失败：该项目已有进行中的自动链' });

  expect(screen.getByText(/已有进行中的自动链/)).toBeTruthy();
});
