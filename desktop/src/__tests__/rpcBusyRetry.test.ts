// @vitest-environment jsdom
/** A0-5 背压：渲染层 rpc 对服务端 busy（-32090）短退避重试；其他错误立即上抛。 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { rpc } from '../services/client';

interface Bridge {
  rpc: (method: string, params: Record<string, unknown>) => Promise<unknown>;
}

function installBridge(rpcImpl: Bridge['rpc']): void {
  (globalThis as unknown as { window: { dramaclip: Bridge } }).window.dramaclip = {
    rpc: rpcImpl,
  };
}

describe('rpc busy 重试（A0-5）', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('busy 一次后成功：退避重试，最终返回结果', async () => {
    vi.useFakeTimers();
    let calls = 0;
    installBridge(() => {
      calls += 1;
      if (calls === 1) return Promise.reject(new Error('[-32090] 服务繁忙（执行池已满）'));
      return Promise.resolve({ ok: true });
    });

    const pending = rpc<{ ok: boolean }>('bgm.library', {});
    await vi.advanceTimersByTimeAsync(300);
    await expect(pending).resolves.toEqual({ ok: true });
    expect(calls).toBe(2);
  });

  it('连续 busy 超过上限：最终抛错（不无限重试）', async () => {
    vi.useFakeTimers();
    let calls = 0;
    installBridge(() => {
      calls += 1;
      return Promise.reject(new Error('[-32090] 服务繁忙'));
    });

    const pending = rpc('bgm.library', {});
    const settled = expect(pending).rejects.toThrow(/32090/);
    await vi.advanceTimersByTimeAsync(300 + 900);
    await settled;
    expect(calls).toBe(3); // 首次 + 两次重试
  });

  it('非 busy 错误立即上抛，不重试', async () => {
    let calls = 0;
    installBridge(() => {
      calls += 1;
      return Promise.reject(new Error('[-32101] 项目不存在'));
    });

    await expect(rpc('project.get', {})).rejects.toThrow(/32101/);
    expect(calls).toBe(1);
  });

  it('成功路径不多发请求', async () => {
    let calls = 0;
    installBridge(() => {
      calls += 1;
      return Promise.resolve({ ok: 1 });
    });

    await expect(rpc('system.ping', {})).resolves.toEqual({ ok: 1 });
    expect(calls).toBe(1);
  });
});