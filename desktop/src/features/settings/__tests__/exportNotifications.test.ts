// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ServiceEvent } from '@dramaclip/protocol';

const handlers = vi.hoisted(() => [] as ((event: ServiceEvent) => void)[]);

vi.mock('../../../services/client', () => ({
  onServiceEvent: (cb: (event: ServiceEvent) => void): (() => void) => {
    handlers.push(cb);
    return () => undefined;
  },
  rpc: vi.fn(),
}));

import { classifyExportTerminal, startExportNotifications } from '../exportNotifications';

function jobEvent(job: Record<string, unknown>): ServiceEvent {
  return {
    type: 'notification',
    method: 'jobs.changed',
    params: { job },
  } as unknown as ServiceEvent;
}

afterEach(() => {
  handlers.length = 0;
  vi.clearAllMocks();
});

function lastHandler(): (event: ServiceEvent) => void {
  const handler = handlers[handlers.length - 1];
  if (!handler) throw new Error('通知订阅未注册');
  return handler;
}

describe('classifyExportTerminal', () => {
  it('导出 completed/failed 识别为终态，带标题与正文', () => {
    const done = classifyExportTerminal(
      jobEvent({ id: 'j1', type: 'export', status: 'completed', label: '第 1 集' }),
    );
    expect(done?.outcome).toBe('completed');
    expect(done?.body).toContain('第 1 集');

    const failed = classifyExportTerminal(
      jobEvent({ id: 'j2', type: 'export', status: 'failed', error: '编码失败' }),
    );
    expect(failed?.outcome).toBe('failed');
    expect(failed?.body).toContain('编码失败');
  });

  it('取消、进行中、非导出任务、坏数据都不通知', () => {
    expect(classifyExportTerminal(jobEvent({ id: 'j', type: 'export', status: 'cancelled' }))).toBeNull();
    expect(classifyExportTerminal(jobEvent({ id: 'j', type: 'export', status: 'running' }))).toBeNull();
    expect(classifyExportTerminal(jobEvent({ id: 'j', type: 'analysis', status: 'completed' }))).toBeNull();
    expect(classifyExportTerminal({ type: 'service-state', state: 'ready' })).toBeNull();
    expect(
      classifyExportTerminal({ type: 'notification', method: 'jobs.changed', params: {} }),
    ).toBeNull();
  });
});

describe('startExportNotifications 门控', () => {
  it('窗口在前台不弹；后台 + 开关开才弹；同一终态去重', async () => {
    const notify = vi.fn();
    let hidden = true;
    startExportNotifications({
      isHidden: () => hidden,
      readEnabled: () => Promise.resolve(true),
      notify,
    });
    const emit = lastHandler();

    // 前台：不弹
    hidden = false;
    emit(jobEvent({ id: 'j1', type: 'export', status: 'completed' }));
    await Promise.resolve();
    expect(notify).not.toHaveBeenCalled();

    // 后台：弹
    hidden = true;
    emit(jobEvent({ id: 'j2', type: 'export', status: 'failed', error: 'x' }));
    await vi.waitFor(() => { expect(notify).toHaveBeenCalledTimes(1); });

    // 同一事件重放：去重
    emit(jobEvent({ id: 'j2', type: 'export', status: 'failed', error: 'x' }));
    await Promise.resolve();
    expect(notify).toHaveBeenCalledTimes(1);
  });

  it('开关关闭时后台也不弹', async () => {
    const notify = vi.fn();
    startExportNotifications({
      isHidden: () => true,
      readEnabled: () => Promise.resolve(false),
      notify,
    });
    lastHandler()(jobEvent({ id: 'j3', type: 'export', status: 'completed' }));
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));
    expect(notify).not.toHaveBeenCalled();
  });

  it('取消的导出不通知', async () => {
    const notify = vi.fn();
    startExportNotifications({
      isHidden: () => true,
      readEnabled: () => Promise.resolve(true),
      notify,
    });
    lastHandler()(jobEvent({ id: 'j4', type: 'export', status: 'cancelled' }));
    await new Promise((r) => setTimeout(r, 0));
    expect(notify).not.toHaveBeenCalled();
  });
});
