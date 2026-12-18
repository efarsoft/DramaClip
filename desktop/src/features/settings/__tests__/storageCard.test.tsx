// @vitest-environment jsdom
/** 存储卡片：画像、工具产物容量提示与清理入口。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { StorageCard } from '../StorageCard';
import { revealInFolder } from '../../../services/client';
import type { StorageInfo, ToolsCleanupResult, ToolsUsageResult } from '@dramaclip/protocol';

const api = vi.hoisted(() => ({ info: vi.fn(), usage: vi.fn(), cleanup: vi.fn() }));

vi.mock('../../../services/client', () => ({
  storageInfo: (): Promise<StorageInfo> => api.info() as Promise<StorageInfo>,
  migrateDataDir: vi.fn(),
  relaunchApp: vi.fn(),
  dismissStorageHint: vi.fn(),
  pickFolder: vi.fn(),
  revealInFolder: vi.fn(() => Promise.resolve({ ok: true })),
  toolsApi: {
    usage: (): Promise<ToolsUsageResult> => api.usage() as Promise<ToolsUsageResult>,
    cleanup: (): Promise<ToolsCleanupResult> => api.cleanup() as Promise<ToolsCleanupResult>,
  },
}));

const INFO: StorageInfo = {
  dataDir: 'C:\\Users\\u\\AppData\\Roaming\\DramaClip\\data',
  defaultDataDir: 'C:\\Users\\u\\AppData\\Roaming\\DramaClip\\data',
  customized: false,
  packaged: true,
  migrationAvailable: true,
  usage: [
    { name: 'models', bytes: 3 * 1024 ** 3 },
    { name: 'outputs', bytes: 500 * 1024 ** 2 },
  ],
  freeBytes: 10 * 1024 ** 3,
  lowDiskHint: true,
};

const USAGE: ToolsUsageResult = {
  bytes: 0,
  job_dirs: 0,
  capacity_bytes: 2 * 1024 ** 3,
  over_capacity: false,
};

beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }));
  class NoResizeObserver {
    observe(): void { /* jsdom 占位 */ }
    unobserve(): void { /* jsdom 占位 */ }
    disconnect(): void { /* jsdom 占位 */ }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

beforeEach(() => {
  api.usage.mockResolvedValue(USAGE);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('StorageCard', () => {
  it('画像上屏：目录、GB 级占用、剩余与紧张标记、迁移按钮可用', async () => {
    api.info.mockResolvedValue(INFO);
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    await waitFor(() => {
      expect(screen.getByText(INFO.dataDir)).toBeTruthy();
    });
    expect(screen.getByText('3.0 GB')).toBeTruthy();
    expect(screen.getByText('500 MB')).toBeTruthy();
    expect(screen.getByText(/空间紧张/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /更改数据目录/ })).toBeTruthy();
  });

  it('工具产物超限时显示红色提示与清理入口', async () => {
    api.info.mockResolvedValue({
      ...INFO,
      usage: [...INFO.usage, { name: 'tools', bytes: 3 * 1024 ** 3 }],
    });
    api.usage.mockResolvedValue({ ...USAGE, bytes: 3 * 1024 ** 3, over_capacity: true });
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    await waitFor(() => {
      expect(screen.getByText('工具产物超限')).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: /清理工具产物/ })).toBeTruthy();
  });

  it('环境变量锁定（migrationAvailable=false）：不出迁移按钮，显示锁定原因', async () => {
    api.info.mockResolvedValue({
      ...INFO,
      packaged: false,
      migrationAvailable: false,
      unavailableReason:
        '当前数据目录由环境变量 DRAMACLIP_DATA_DIR 指定（自动化或规模测试运行）。',
    });
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    await waitFor(() => {
      expect(screen.getByText(INFO.dataDir)).toBeTruthy();
    });
    expect(screen.queryByRole('button', { name: /更改数据目录/ })).toBeNull();
    expect(screen.getByText(/DRAMACLIP_DATA_DIR/)).toBeTruthy();
  });

  it('普通开发态未锁定：与打包版一样给出迁移按钮', async () => {
    api.info.mockResolvedValue({ ...INFO, packaged: false, migrationAvailable: true });
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    await waitFor(() => {
      expect(screen.getByText(INFO.dataDir)).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: /更改数据目录/ })).toBeTruthy();
  });

  it('打开目录按钮在资源管理器中定位当前数据目录', async () => {
    api.info.mockResolvedValue(INFO);
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    const open = await screen.findByRole('button', { name: '打开目录' });
    fireEvent.click(open);
    await waitFor(() => {
      expect(revealInFolder).toHaveBeenCalledWith(INFO.dataDir);
    });
  });

  it('画像取不到：显示不可用行，不装死', async () => {
    api.info.mockRejectedValue(new Error('ipc down'));
    render(
      <AntdApp>
        <StorageCard />
      </AntdApp>,
    );
    await waitFor(() => {
      expect(screen.getByText('存储信息不可用')).toBeTruthy();
    });
  });
});
