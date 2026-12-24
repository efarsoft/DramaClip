// @vitest-environment jsdom
/**
 * 自动链轮询 hook：首拉选择可见链；动作带 version；失败落错误并刷新；
 * 切换项目后旧项目的迟到响应不得覆盖新项目状态。
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup } from '@testing-library/react';
import type { ProductionChain } from '../chainModel';
import { useProductionChain } from '../useProductionChain';

const list = vi.hoisted(() => vi.fn());
const pause = vi.hoisted(() => vi.fn());
const resume = vi.hoisted(() => vi.fn());
const cancel = vi.hoisted(() => vi.fn());
const start = vi.hoisted(() => vi.fn());

vi.mock('../../../services/productionChainApi', () => ({
  productionChainApi: {
    list: (projectId: string): unknown => list(projectId),
    pause: (id: string, version?: number): unknown => pause(id, version),
    resume: (id: string, version?: number): unknown => resume(id, version),
    cancel: (id: string, version?: number): unknown => cancel(id, version),
    start: (projectId: string, params?: unknown): unknown => start(projectId, params),
    get: vi.fn(),
  },
}));

function chain(overrides: Partial<ProductionChain> = {}): ProductionChain {
  return {
    id: 'c1',
    project_id: 'p1',
    trigger_source: 'import',
    status: 'running',
    stage: 'exporting',
    settings: {},
    scope: {},
    totals: {},
    waiting: [],
    stop_reason: '',
    version: 2,
    created_at: 1,
    updated_at: 1,
    ...overrides,
  };
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((innerResolve) => {
    resolve = innerResolve;
  });
  return { promise, resolve };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('首次加载暴露列表中的活跃链', async () => {
  list.mockResolvedValue([chain()]);
  const { result } = renderHook(() => useProductionChain('p1'));

  await waitFor(() => {
    expect(result.current.chain?.id).toBe('c1');
  });
  expect(list).toHaveBeenCalledWith('p1');
  expect(result.current.loading).toBe(false);
});

it('没有可见链时为 null（终态完成不常驻）', async () => {
  list.mockResolvedValue([chain({ status: 'done' })]);
  const { result } = renderHook(() => useProductionChain('p1'));

  await waitFor(() => {
    expect(result.current.loading).toBe(false);
  });
  expect(result.current.chain).toBeNull();
});

it('暂停携带当前 version，成功后用返回链更新', async () => {
  list.mockResolvedValue([chain()]);
  pause.mockResolvedValue(chain({ status: 'paused', version: 3 }));
  const { result } = renderHook(() => useProductionChain('p1'));
  await waitFor(() => {
    expect(result.current.chain?.id).toBe('c1');
  });

  let ok = false;
  await act(async () => {
    ok = await result.current.act('pause');
  });

  expect(ok).toBe(true);
  expect(pause).toHaveBeenCalledWith('c1', 2);
  expect(result.current.chain?.status).toBe('paused');
  expect(result.current.actionPending).toBeNull();
});

it('动作失败写入错误并强制刷新拿最新 version，返回 false', async () => {
  list.mockResolvedValue([chain()]);
  pause.mockRejectedValue(new Error('版本冲突'));
  const { result } = renderHook(() => useProductionChain('p1'));
  await waitFor(() => {
    expect(result.current.chain?.id).toBe('c1');
  });
  const callsBeforeFailure = list.mock.calls.length;

  let ok = true;
  await act(async () => {
    ok = await result.current.act('pause');
  });

  expect(ok).toBe(false);
  expect(result.current.actionError).toContain('版本冲突');
  expect(list.mock.calls.length).toBeGreaterThan(callsBeforeFailure);
});

it('切换项目后，旧项目迟到响应不覆盖新项目链', async () => {
  const first = deferred<ProductionChain[]>();
  list.mockImplementation((projectId: string) =>
    projectId === 'p1' ? first.promise : Promise.resolve([chain({ id: 'p2-chain', project_id: 'p2' })]),
  );

  const { result, rerender } = renderHook(({ id }) => useProductionChain(id), {
    initialProps: { id: 'p1' },
  });

  rerender({ id: 'p2' });
  await waitFor(() => {
    expect(result.current.chain?.id).toBe('p2-chain');
  });

  await act(async () => {
    first.resolve([chain({ id: 'stale-p1', project_id: 'p1' })]);
    // 放行旧请求 resolve 后的续体微任务，再断言它没有回写当前项目。
    await Promise.resolve();
  });

  expect(result.current.chain?.id).toBe('p2-chain');
});

it('start 携带手动触发与每批上限，成功后直接接管新链', async () => {
  list.mockResolvedValue([]);
  const created = chain({ id: 'new-chain', status: 'enrolled', stage: '' });
  start.mockResolvedValue(created);
  const { result } = renderHook(() => useProductionChain('p1'));
  await waitFor(() => {
    expect(result.current.loading).toBe(false);
  });

  let ok = false;
  await act(async () => {
    ok = await result.current.start(3, { modes: ['dialogue_narration'], k: 1 });
  });

  expect(ok).toBe(true);
  expect(start).toHaveBeenCalledWith('p1', {
    trigger: 'manual',
    settings: {
      batch_exports: 3,
      plan: { modes: ['dialogue_narration'], k: 1 },
    },
  });
  expect(result.current.chain?.id).toBe('new-chain');
  expect(result.current.starting).toBe(false);
});

it('start 冲突或失败时落错误并强制刷新出占用链，返回 false', async () => {
  list
    .mockResolvedValueOnce([])
    .mockResolvedValue([chain({ id: 'occupying', status: 'paused' })]);
  start.mockRejectedValue(new Error('该项目已有进行中的自动链'));
  const { result } = renderHook(() => useProductionChain('p1'));
  await waitFor(() => {
    expect(result.current.loading).toBe(false);
  });

  let ok = true;
  await act(async () => {
    ok = await result.current.start(3, { modes: ['dialogue_narration'], k: 1 });
  });

  expect(ok).toBe(false);
  expect(result.current.startError).toContain('已有进行中的自动链');
  await waitFor(() => {
    expect(result.current.chain?.id).toBe('occupying');
  });
});
