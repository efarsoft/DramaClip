// @vitest-environment jsdom
/**
 * 自动驾驶条：阶段计数、待处理原因深链、暂停/继续/终止操作位与 CAS 错误回显。
 * 终止必须二次确认；致命终态不给无效的继续/暂停。
 */
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { AutopilotBar } from '../AutopilotBar';
import type { ProductionChain } from '../chainModel';

/** jsdom 缺 ResizeObserver（antd Popconfirm 浮层要用）：环境假象，不是被测判据。 */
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

afterEach(() => {
  cleanup();
});

function chain(overrides: Partial<ProductionChain> = {}): ProductionChain {
  return {
    id: 'c1',
    project_id: 'p1',
    trigger_source: 'import',
    status: 'running',
    stage: 'exporting',
    settings: {},
    scope: {},
    totals: { submitted: 3 },
    waiting: [],
    stop_reason: '',
    version: 2,
    created_at: 1,
    updated_at: 1,
    ...overrides,
  };
}

function renderBar(props: Partial<Parameters<typeof AutopilotBar>[0]> = {}) {
  const onAction = vi.fn();
  const onDismissError = vi.fn();
  const onLocatePlan = vi.fn();
  render(
    <AutopilotBar
      chain={chain()}
      actionPending={null}
      actionError=""
      onAction={onAction}
      onDismissError={onDismissError}
      onLocatePlan={onLocatePlan}
      {...props}
    />,
  );
  return { onAction, onDismissError, onLocatePlan };
}

it('出片中显示阶段与真实计数，提供暂停/终止而不提供继续', () => {
  renderBar();
  expect(screen.getByTestId('autopilot-bar')).toBeTruthy();
  expect(screen.getByText('自动出片中')).toBeTruthy();
  expect(screen.getByText(/已提交 3/)).toBeTruthy();
  expect(screen.getByRole('button', { name: /暂\s*停/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: /终\s*止/ })).toBeTruthy();
  expect(screen.queryByRole('button', { name: /继\s*续/ })).toBeNull();
});

it('待人工默认展开原因，带方案 id 的项可回审查定位', () => {
  const waiting = chain({
    status: 'waiting_human',
    stage: 'exporting',
    waiting: [
      { reason_code: 'voice_unavailable', message: '缺少可用音色' },
      { reason_code: 'export_rejected', message: '旁白不可渲染', plan_id: 'plan-9' },
    ],
  });
  const { onLocatePlan } = renderBar({ chain: waiting });

  expect(screen.getByText('待你处理 2 项后继续')).toBeTruthy();
  expect(screen.getByText('缺少可用音色')).toBeTruthy();
  expect(screen.getByText('旁白不可渲染')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '查看方案' }));
  expect(onLocatePlan).toHaveBeenCalledWith('plan-9');
});

it('引擎/预算类原因给处理入口动作；聚合熔断原因不臆造按钮', () => {
  const waiting = chain({
    status: 'waiting_human',
    stage: 'exporting',
    waiting: [
      { reason_code: 'voice_unavailable', message: '缺少可用音色' },
      { reason_code: 'export_budget_cap', message: '已达本剧上限' },
      { reason_code: 'failure_circuit', message: '连续失败已熔断' },
    ],
  });
  const onReasonAction = vi.fn();
  renderBar({ chain: waiting, onReasonAction });

  fireEvent.click(screen.getByRole('button', { name: '检查配音引擎' }));
  expect(onReasonAction).toHaveBeenCalledWith('ttsEngine');
  fireEvent.click(screen.getByRole('button', { name: '调整出片上限' }));
  expect(onReasonAction).toHaveBeenCalledWith('autopilotBudget');
  expect(screen.queryByRole('button', { name: /熔断|失败/ })).toBeNull();
});

it('未接原因动作回调时不渲染入口按钮，仅保留文案', () => {
  const waiting = chain({
    status: 'waiting_human',
    waiting: [{ reason_code: 'asr_unavailable', message: '转写引擎不可用' }],
  });
  renderBar({ chain: waiting });
  expect(screen.getByText('转写引擎不可用')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '检查转写引擎' })).toBeNull();
});

it('暂停态点继续触发 resume；动作进行中操作按钮禁用并显示 loading', () => {
  const paused = chain({ status: 'paused', stage: 'exporting' });
  const onAction = vi.fn();
  const view = render(
    <AutopilotBar
      chain={paused}
      actionPending={null}
      actionError=""
      onAction={onAction}
      onDismissError={vi.fn()}
    />,
  );

  fireEvent.click(view.getByRole('button', { name: /继\s*续/ }));
  expect(onAction).toHaveBeenCalledWith('resume');

  view.rerender(
    <AutopilotBar
      chain={paused}
      actionPending="resume"
      actionError=""
      onAction={onAction}
      onDismissError={vi.fn()}
    />,
  );
  const resumeButton = screen.getByRole('button', { name: /继\s*续/ });
  expect(resumeButton.hasAttribute('disabled')).toBe(true);
  const cancelButton = screen.getByRole('button', { name: /终\s*止/ });
  expect(cancelButton.hasAttribute('disabled')).toBe(true);
});

it('致命终态不提供暂停/继续/终止，无明细时给兜底说明', () => {
  renderBar({ chain: chain({ status: 'failed_fatal', stage: 'exporting' }) });
  expect(screen.getByText('遇到不可恢复错误，已停止')).toBeTruthy();
  expect(screen.queryByRole('button', { name: /暂\s*停/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /继\s*续/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /终\s*止/ })).toBeNull();
  expect(screen.getByText(/作业中心与成片记录/)).toBeTruthy();
});

it('动作错误可关闭', () => {
  const { onDismissError } = renderBar({ actionError: '继续失败：版本冲突' });
  expect(screen.getByText('继续失败：版本冲突')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /close|关闭/i }));
  expect(onDismissError).toHaveBeenCalledTimes(1);
});

it('终止需在二次确认浮层确认后才回调 cancel', async () => {
  const { onAction } = renderBar();
  fireEvent.click(screen.getByRole('button', { name: /终\s*止/ }));

  const confirmTitle = await screen.findByText('终止自动出片？');
  const popover = confirmTitle.closest('.ant-popover') ?? confirmTitle.parentElement;
  expect(popover).not.toBeNull();
  fireEvent.click(within(popover as HTMLElement).getByRole('button', { name: /终\s*止/ }));
  expect(onAction).toHaveBeenCalledWith('cancel');
});
