// @vitest-environment jsdom
/**
 * 自动链召回通知：只认 production_chain.changed 的待人工/致命/完成态，
 * 文案取 waiting 首条与成片计数，点击深链按是否有责任方案/终态分流；
 * 前台不弹、开关关闭不弹、同链同版本去重，点击回调带出跳转路径。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ServiceEvent } from '@dramaclip/protocol';

const handlers = vi.hoisted(() => [] as ((event: ServiceEvent) => void)[]);
const rpc = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  onServiceEvent: (cb: (event: ServiceEvent) => void): (() => void) => {
    handlers.push(cb);
    return () => undefined;
  },
  rpc,
}));

import {
  AUTOPILOT_NOTIFY_KEY,
  classifyChainEvent,
  startChainNotifications,
} from '../chainNotifications';

function chainEvent(chain: Record<string, unknown>): ServiceEvent {
  return {
    type: 'notification',
    method: 'production_chain.changed',
    params: { chain },
  } as unknown as ServiceEvent;
}

function chain(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'c1',
    project_id: 'p1',
    status: 'waiting_human',
    version: 3,
    waiting: [],
    totals: {},
    ...overrides,
  };
}

afterEach(() => {
  handlers.length = 0;
  vi.clearAllMocks();
});

function lastHandler(): (event: ServiceEvent) => void {
  const handler = handlers[handlers.length - 1];
  if (!handler) throw new Error('链通知订阅未注册');
  return handler;
}

describe('classifyChainEvent', () => {
  it('待人工取首条原因，带方案时深链回审查', () => {
    const item = classifyChainEvent(
      chainEvent(
        chain({
          waiting: [
            { reason_code: 'voice_unavailable', message: '缺少可用音色', plan_id: 'plan-9' },
          ],
        }),
      ),
    );
    expect(item?.title).toBe('自动出片需要你处理');
    expect(item?.body).toBe('缺少可用音色');
    expect(item?.path).toContain('focus=review');
    expect(item?.path).toContain('plan=plan-9');
    expect(item?.dedupeKey).toBe('c1:3:waiting_human');
  });

  it('多条待处理在正文标注总数；无方案时落剧空间顶部状态条', () => {
    const item = classifyChainEvent(
      chainEvent(
        chain({
          waiting: [
            { reason_code: 'asr_unavailable', message: '转写引擎不可用' },
            { reason_code: 'export_budget_cap', message: '已达上限' },
          ],
        }),
      ),
    );
    expect(item?.body).toContain('转写引擎不可用');
    expect(item?.body).toContain('共 2 项');
    expect(item?.path).toBe('/drama/p1?focus=overview');
  });

  it('致命停止用兜底文案；完成态带成片数并跳成片库', () => {
    const fatal = classifyChainEvent(chainEvent(chain({ status: 'failed_fatal', waiting: [] })));
    expect(fatal?.title).toBe('自动出片已停止');
    expect(fatal?.body).toContain('不可恢复错误');

    const done = classifyChainEvent(
      chainEvent(chain({ status: 'done', totals: { rendered_completed: 5 } })),
    );
    expect(done?.title).toBe('自动出片已完成');
    expect(done?.body).toContain('5');
    expect(done?.path).toBe('/drama/p1?focus=export');
  });

  it('活跃/暂停态、其他事件与坏载荷不通知', () => {
    expect(classifyChainEvent(chainEvent(chain({ status: 'running' })))).toBeNull();
    expect(classifyChainEvent(chainEvent(chain({ status: 'paused' })))).toBeNull();
    expect(
      classifyChainEvent({ type: 'notification', method: 'jobs.changed', params: {} }),
    ).toBeNull();
    expect(
      classifyChainEvent({
        type: 'notification',
        method: 'production_chain.changed',
        params: {},
      }),
    ).toBeNull();
  });
});

describe('startChainNotifications 门控与点击', () => {
  it('前台不弹；后台弹且同链同版本去重；点击带出跳转', async () => {
    const notify = vi.fn();
    const onOpen = vi.fn();
    let hidden = false;
    startChainNotifications({
      isHidden: () => hidden,
      readEnabled: () => Promise.resolve(true),
      notify,
      onOpen,
    });
    const emit = lastHandler();

    // 前台：不弹（同一终态先做去重，之后后台重放也不补弹，与导出通知一致）。
    emit(chainEvent(chain({ version: 2 })));
    await Promise.resolve();
    expect(notify).not.toHaveBeenCalled();

    hidden = true;
    emit(chainEvent(chain({ version: 3 })));
    await vi.waitFor(() => { expect(notify).toHaveBeenCalledTimes(1); });

    // 同 version 事件重放不重复弹。
    emit(chainEvent(chain({ version: 3 })));
    await Promise.resolve();
    expect(notify).toHaveBeenCalledTimes(1);

    const onClick = notify.mock.calls[0]?.[2] as () => void;
    onClick();
    expect(onOpen).toHaveBeenCalledWith('/drama/p1?focus=overview');
  });

  it('开关明确关闭时后台也不弹', async () => {
    const notify = vi.fn();
    startChainNotifications({
      isHidden: () => true,
      readEnabled: () => Promise.resolve(false),
      notify,
    });
    lastHandler()(chainEvent(chain({ version: 4 })));
    await new Promise((r) => setTimeout(r, 0));
    expect(notify).not.toHaveBeenCalled();
  });

  it('设置缺键（旧服务/备份）默认开启召回', async () => {
    rpc.mockResolvedValue({});
    const notify = vi.fn();
    startChainNotifications({ isHidden: () => true, notify });
    lastHandler()(chainEvent(chain({ version: 5 })));
    await vi.waitFor(() => { expect(notify).toHaveBeenCalledTimes(1); });
    expect(rpc).toHaveBeenCalledWith('settings.get');
    expect(AUTOPILOT_NOTIFY_KEY).toBe('desktop.notify_autopilot');
  });
});
