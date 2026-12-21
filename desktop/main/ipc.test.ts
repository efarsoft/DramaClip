// @vitest-environment node
/** ipcMain 通道登记守卫（W13·ipc.ts 零测试缺口收口）：
 *  ① 通道清单与登记次数（每通道恰好一个 handle）；
 *  ② rpc 通道白名单：未知方法拒绝、已知方法转发；
 *  ③ copyFiles 撞名 -1 后缀不吞别人文件；
 *  ④ broadcastEvent 逐窗广播；⑤ 伪造 sender/子 frame/非法 origin 全部拒绝。
 * electron 全 mock（main 代码不在 jsdom 跑）。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Mock } from 'vitest';

const handles = new Map<string, Mock>();
const electronMocks = vi.hoisted(() => {
  const mainFrame = { url: 'file:///app/index.html', isDestroyed: () => false };
  const sender = { isDestroyed: () => false };
  const window = {
    isDestroyed: () => false,
    webContents: { mainFrame },
  };
  return { mainFrame, sender, window };
});
const TRUSTED_FRAME_URL = electronMocks.mainFrame.url;

vi.mock('electron', () => ({
  ipcMain: {
    handle: vi.fn((channel: string, handler: Mock) => {
      handles.set(channel, handler);
    }),
  },
  BrowserWindow: { fromWebContents: vi.fn(() => electronMocks.window) },
  app: { getPath: vi.fn(() => 'C:\\userData') },
  shell: { showItemInFolder: vi.fn() },
}));

vi.mock('../services/storage', () => ({
  dataDirLockReason: vi.fn(() => null),
  freeBytes: vi.fn(() => Promise.resolve(1 << 30)),
  loadAppConfig: vi.fn(() => ({})),
  lowDiskHintActive: vi.fn(() => false),
  migrateDataDir: vi.fn(() => Promise.resolve({ moved: [], skipped: [] })),
  saveAppConfig: vi.fn(),
  storageUsage: vi.fn(() => Promise.resolve({ used: 1 })),
}));

vi.mock('./services/dialog', () => ({
  pickFolder: vi.fn(),
  pickVideoFile: vi.fn(),
  pickAudioFile: vi.fn(),
  pickAudioFiles: vi.fn(),
  saveTextFile: vi.fn(),
  saveJsonFile: vi.fn(),
  pickJsonFile: vi.fn(),
}));

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { BrowserWindow } from 'electron';
import { pickVideoFile } from './services/dialog';
import type { IpcContext } from './ipc';
import { broadcastEvent, registerIpc, resolveDataPaths } from './ipc';
import { DEFAULT_RPC_TIMEOUT_MS, timeoutFor } from './services/rpc-timeouts';

let dataRoot = '';
let registeredWindows = [electronMocks.window];
const trustedEvent = { sender: electronMocks.sender, senderFrame: electronMocks.mainFrame };

const context = {
  rpc: vi.fn(() => Promise.resolve({ ok: true })),
  restartService: vi.fn(),
  appVersion: () => '0.2.5',
  dataPaths: () => resolveDataPaths(dataRoot),
  defaultDataDir: () => path.join(dataRoot, 'default-data'),
  windows: () => registeredWindows as unknown as BrowserWindow[],
  isTrustedFrameUrl: (url: string) => url === TRUSTED_FRAME_URL,
};

beforeEach(() => {
  dataRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'ipc-data-'));
  registeredWindows = [electronMocks.window];
  electronMocks.mainFrame.url = TRUSTED_FRAME_URL;
  handles.clear();
  registerIpc(context);
});

afterEach(() => {
  vi.clearAllMocks();
  fs.rmSync(dataRoot, { recursive: true, force: true });
});

describe('resolveDataPaths', () => {
  it('五个锚点全部落在 dataDir 下（ADR-009 同名约定）', () => {
    const paths = resolveDataPaths('C:\\data');
    expect(paths.root).toBe('C:\\data');
    for (const key of ['outputs', 'models', 'logs', 'trash'] as const) {
      expect(paths[key].startsWith('C:\\data')).toBe(true);
    }
  });

  it('显式传入的外部导出根覆盖默认 data/outputs（成片与可清理数据分离）', () => {
    const paths = resolveDataPaths('C:\\data', 'D:\\Documents\\DramaClip\\outputs');
    expect(paths.outputs).toBe('D:\\Documents\\DramaClip\\outputs');
    expect(paths.models).toBe('C:\\data\\models');
  });
});

describe('通道登记清单', () => {
  it('每通道恰好登记一个 handle，无重复无遗漏', () => {
    const expected = [
      'rpc',
      'app:version',
      'app:paths',
      'app:relaunch',
      'window:control',
      'dialog:pickFolder',
      'dialog:pickVideoFile',
      'dialog:pickAudioFile',
      'dialog:pickAudioFiles',
      'dialog:saveTextFile',
      'dialog:saveJson',
      'dialog:pickJson',
      'shell:reveal',
      'shell:copyFiles',
      'service:restart',
      'storage:info',
      'storage:migrate',
      'storage:dismissHint',
    ];
    expect([...handles.keys()].sort()).toEqual(expected.slice().sort());
  });
});

describe('选片预览授权', () => {
  it('视频选择成功后精确 grant 所选路径；用户取消（null）不 grant', async () => {
    const grants = { grant: vi.fn(), has: vi.fn(() => false) };
    registerIpc(context, grants);
    const handler = handles.get('dialog:pickVideoFile');
    if (handler === undefined) throw new Error('pickVideoFile 通道未登记');

    vi.mocked(pickVideoFile).mockResolvedValueOnce('E:\\dl\\a.mp4');
    await expect(handler(trustedEvent)).resolves.toBe('E:\\dl\\a.mp4');
    expect(grants.grant).toHaveBeenCalledTimes(1);
    expect(grants.grant).toHaveBeenCalledWith('E:\\dl\\a.mp4');

    vi.mocked(pickVideoFile).mockResolvedValueOnce(null);
    await handler(trustedEvent);
    expect(grants.grant).toHaveBeenCalledTimes(1);
  });
});

describe('IPC 可信来源守卫', () => {
  const invokeRpc = (event: unknown, method: unknown = 'jobs.list'): Promise<unknown> => {
    const handler = handles.get('rpc');
    if (handler === undefined) throw new Error('rpc 通道未登记');
    return handler(event, method, {}) as Promise<unknown>;
  };

  it('未登记窗口的 sender 拒绝，且不转发 RPC', async () => {
    registeredWindows = [];
    await expect(invokeRpc(trustedEvent)).rejects.toThrow('不受信任的 IPC 来源');
    expect(context.rpc).not.toHaveBeenCalled();
  });

  it('子 frame 即使同源也拒绝', async () => {
    const childFrame = { url: TRUSTED_FRAME_URL, isDestroyed: () => false };
    await expect(
      invokeRpc({ sender: electronMocks.sender, senderFrame: childFrame }),
    ).rejects.toThrow('不受信任的 IPC 来源');
    expect(context.rpc).not.toHaveBeenCalled();
  });

  it('主 frame 导航到非法 origin 后拒绝', async () => {
    electronMocks.mainFrame.url = 'https://evil.example/';
    await expect(invokeRpc(trustedEvent)).rejects.toThrow('不受信任的 IPC 来源');
    expect(context.rpc).not.toHaveBeenCalled();
  });

  it('缺失 senderFrame 拒绝', async () => {
    await expect(
      invokeRpc({ sender: electronMocks.sender, senderFrame: null }),
    ).rejects.toThrow('不受信任的 IPC 来源');
    expect(context.rpc).not.toHaveBeenCalled();
  });
});

describe('rpc 通道白名单', () => {
  const callRpc = async (method: unknown, params: unknown = {}): Promise<unknown> => {
    const handler = handles.get('rpc');
    if (handler === undefined) throw new Error('rpc 通道未登记');
    return await handler(trustedEvent, method, params);
  };

  it('未知方法直接拒绝，不转发给服务端', async () => {
    await expect(callRpc('not_a_method')).rejects.toThrow('未知 RPC 方法');
    expect(context.rpc).not.toHaveBeenCalled();
  });

  it('已知方法原样转发且 params 非对象时兜成空对象', async () => {
    const result = (await callRpc('jobs.list', { limit: 5 })) as { ok: boolean };
    expect(result.ok).toBe(true);
    // 第三个参数是按方法给的预算（rpc-timeouts.ts），不再一律 30s
    expect(context.rpc).toHaveBeenCalledWith('jobs.list', { limit: 5 }, 30_000);
    await callRpc('jobs.list', '脏参数');
    expect(context.rpc).toHaveBeenLastCalledWith('jobs.list', {}, 30_000);
  });

  it('重活方法带更长的预算（扫集/规划不再假超时）', async () => {
    await callRpc('project.scan_episodes', { project_id: 'p1' });
    expect(context.rpc).toHaveBeenCalledWith(
      'project.scan_episodes',
      { project_id: 'p1' },
      expect.any(Number),
    );
    expect(timeoutFor('project.scan_episodes')).toBeGreaterThan(DEFAULT_RPC_TIMEOUT_MS);
  });

  it('ASR 自检预算放宽到 10 分钟，覆盖 Vulkan/CPU 冷载与字级对齐', async () => {
    await callRpc('engines.selftest', { model_id: 'audiocpp-moss-asr' });
    expect(context.rpc).toHaveBeenCalledWith(
      'engines.selftest',
      { model_id: 'audiocpp-moss-asr' },
      600_000,
    );
  });

  it('转发失败在主进程留一行痕迹（用户报错的唯一对账依据）', async () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    context.rpc.mockRejectedValueOnce(new Error('RPC 超时: jobs.list'));
    await expect(callRpc('jobs.list')).rejects.toThrow('RPC 超时');
    expect(spy).toHaveBeenCalledWith(expect.stringContaining('[rpc] jobs.list 失败'));
    spy.mockRestore();
  });
});

describe('shell:copyFiles 撞名后缀', () => {
  it('同名文件加 -1 后缀，不覆盖既有文件', async () => {
    const dir = path.join(dataRoot, 'src');
    fs.mkdirSync(dir, { recursive: true });
    const srcA = path.join(dir, 'a.txt');
    const srcB = path.join(dir, 'b.txt');
    fs.writeFileSync(srcA, 'first');
    fs.writeFileSync(srcB, 'second');
    const destDir = path.join(dataRoot, 'dest');
    fs.mkdirSync(destDir);
    const existing = path.join(destDir, 'a.txt');
    fs.writeFileSync(existing, 'do-not-overwrite');

    const handler = handles.get('shell:copyFiles');
    const result = (await handler?.(trustedEvent, [srcA, srcB], destDir)) as {
      copied: string[];
      failed: unknown[];
    };
    expect(result.failed).toEqual([]);
    expect(fs.readFileSync(path.join(destDir, 'a.txt'), 'utf8')).toBe('do-not-overwrite');
    expect(fs.readFileSync(path.join(destDir, 'a-1.txt'), 'utf8')).toBe('first');
    expect(fs.readFileSync(path.join(destDir, 'b.txt'), 'utf8')).toBe('second');
  });

  it('数据目录外的源文件拒绝复制（不把本机任意文件交给渲染层）', async () => {
    const outside = fs.mkdtempSync(path.join(os.tmpdir(), 'ipc-outside-'));
    try {
      const secret = path.join(outside, 'secret.txt');
      fs.writeFileSync(secret, 'secret');
      const destDir = path.join(dataRoot, 'dest-outside');
      const handler = handles.get('shell:copyFiles');
      const result = (await handler?.(trustedEvent, [secret], destDir)) as {
        copied: string[];
        failed: { reason: string }[];
      };
      expect(result.copied).toEqual([]);
      expect(result.failed[0]?.reason).toContain('数据目录');
    } finally {
      fs.rmSync(outside, { recursive: true, force: true });
    }
  });

  it('默认成片导出目录在数据目录外时，其中成片允许复制', async () => {
    const exportsDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ipc-exports-'));
    try {
      const film = path.join(exportsDir, 'film.mp4');
      fs.writeFileSync(film, 'binary');
      const destDir = path.join(dataRoot, 'dest-exports');
      const externalContext = {
        ...context,
        dataPaths: () => ({ ...resolveDataPaths(dataRoot), outputs: exportsDir }),
      };
      registerIpc(externalContext);
      const handler = handles.get('shell:copyFiles');
      const result = (await handler?.(trustedEvent, [film], destDir)) as {
        copied: string[];
        failed: unknown[];
      };
      expect(result.failed).toEqual([]);
      expect(fs.existsSync(path.join(destDir, 'film.mp4'))).toBe(true);
    } finally {
      fs.rmSync(exportsDir, { recursive: true, force: true });
    }
  });
});

describe('shell:reveal 路径范围', () => {
  it('数据目录外返回失败，不调用系统资源管理器', async () => {
    const outside = fs.mkdtempSync(path.join(os.tmpdir(), 'ipc-reveal-'));
    try {
      const file = path.join(outside, 'a.txt');
      fs.writeFileSync(file, 'x');
      const handler = handles.get('shell:reveal');
      const result = (await handler?.(trustedEvent, file)) as { ok: boolean; reason?: string };
      expect(result.ok).toBe(false);
      expect(result.reason).toContain('数据目录');
    } finally {
      fs.rmSync(outside, { recursive: true, force: true });
    }
  });

  it('默认成片导出目录在数据目录外时放行，且不额外查询自定义导出设置', async () => {
    const exportsDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ipc-reveal-exports-'));
    const settingsRpc = vi.fn(() => Promise.resolve({}));
    try {
      const film = path.join(exportsDir, 'film.mp4');
      fs.writeFileSync(film, 'x');
      const externalContext = {
        ...context,
        rpc: settingsRpc,
        dataPaths: () => ({ ...resolveDataPaths(dataRoot), outputs: exportsDir }),
      };
      registerIpc(externalContext);
      const handler = handles.get('shell:reveal');
      const result = (await handler?.(trustedEvent, film)) as { ok: boolean };
      expect(result.ok).toBe(true);
      expect(settingsRpc).not.toHaveBeenCalled();
    } finally {
      fs.rmSync(exportsDir, { recursive: true, force: true });
    }
  });
});

describe('broadcastEvent', () => {
  it('逐窗广播：windows() 的每个目标各收到一份事件', () => {
    const sent: string[] = [];
    const makeWindow = (name: string) => ({
      isDestroyed: () => false,
      webContents: {
        send: (channel: string, payload: unknown) => {
          sent.push(`${name}:${channel}:${(payload as { method: string }).method}`);
        },
      },
    });
    const targets = [makeWindow('a'), makeWindow('b')];
    const ctx = { ...context, windows: () => targets };
    broadcastEvent(ctx as unknown as IpcContext, {
      type: 'notification',
      method: 'models.download_progress',
      params: {},
    });
    expect(sent).toEqual([
      'a:service:event:models.download_progress',
      'b:service:event:models.download_progress',
    ]);
  });
});
