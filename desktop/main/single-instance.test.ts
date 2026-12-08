// @vitest-environment node
/** 单实例锁：防「启动慢时又双击一次」起出第二个服务操作同一个数据目录。
 * 只在打包态生效——开发态与安装版共用用户数据目录（锁按它算），加锁会互相顶掉。 */
import { describe, expect, it, vi } from 'vitest';
import { claimSingleInstance, type FocusableWindow, type SingleInstanceHost } from './single-instance';

interface Harness {
  readonly host: SingleInstanceHost;
  readonly listeners: (() => void)[];
  readonly lockRequests: ReturnType<typeof vi.fn<() => boolean>>;
  readonly quit: ReturnType<typeof vi.fn<() => void>>;
}

interface WindowSpy extends FocusableWindow {
  readonly isMinimized: ReturnType<typeof vi.fn<() => boolean>>;
  readonly restore: ReturnType<typeof vi.fn<() => void>>;
  readonly show: ReturnType<typeof vi.fn<() => void>>;
  readonly focus: ReturnType<typeof vi.fn<() => void>>;
}

function makeHost(isPackaged: boolean, lockGranted: boolean): Harness {
  const listeners: (() => void)[] = [];
  const lockRequests = vi.fn(() => lockGranted);
  const quit = vi.fn();
  const host: SingleInstanceHost = {
    isPackaged,
    requestSingleInstanceLock: lockRequests,
    on: (_event, listener) => {
      listeners.push(listener);
    },
    quit,
  };
  return { host, listeners, lockRequests, quit };
}

function makeWindow(minimized = false): WindowSpy {
  return { isMinimized: vi.fn(() => minimized), restore: vi.fn(), show: vi.fn(), focus: vi.fn() };
}

function secondLaunch(harness: Harness): void {
  const handler = harness.listeners[0];
  if (handler === undefined) throw new Error('首实例应登记二次启动的响应');
  handler();
}

describe('claimSingleInstance', () => {
  it('打包态首实例：认领成功；再双击一次时把已有窗口提到前台', () => {
    const harness = makeHost(true, true);
    const window = makeWindow();
    expect(claimSingleInstance(harness.host, () => window)).toBe(true);
    expect(harness.quit).not.toHaveBeenCalled();
    expect(harness.lockRequests).toHaveBeenCalledOnce();

    secondLaunch(harness);
    expect(window.show).toHaveBeenCalledOnce();
    expect(window.focus).toHaveBeenCalledOnce();
    expect(window.restore).not.toHaveBeenCalled();
  });

  it('窗口最小化时先还原再聚焦', () => {
    const harness = makeHost(true, true);
    const window = makeWindow(true);
    claimSingleInstance(harness.host, () => window);
    secondLaunch(harness);
    expect(window.restore).toHaveBeenCalledOnce();
    expect(window.show).not.toHaveBeenCalled();
    expect(window.focus).toHaveBeenCalledOnce();
  });

  it('打包态、已有实例在跑：立刻退出，不登记二次启动响应', () => {
    const harness = makeHost(true, false);
    expect(claimSingleInstance(harness.host, makeWindow)).toBe(false);
    expect(harness.quit).toHaveBeenCalledOnce();
    expect(harness.lockRequests).toHaveBeenCalledOnce();
    expect(harness.listeners).toHaveLength(0);
  });

  it('开发态不加锁：与安装版共用用户数据目录，加锁会互相顶掉', () => {
    const harness = makeHost(false, false);
    expect(claimSingleInstance(harness.host, makeWindow)).toBe(true);
    expect(harness.lockRequests).not.toHaveBeenCalled();
    expect(harness.quit).not.toHaveBeenCalled();
    expect(harness.listeners).toHaveLength(0);
  });

  it('窗口还没建出来时收到二次启动事件不报错', () => {
    const harness = makeHost(true, true);
    claimSingleInstance(harness.host, () => null);
    expect(() => {
      secondLaunch(harness);
    }).not.toThrow();
  });
});
