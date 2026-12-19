// @vitest-environment jsdom
/** BGM 一键导入：选文件/文件夹 → 选情绪 → 复制入库结果与跳过明细。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { BgmLibrary } from '../BgmLibrary';

const mocks = vi.hoisted(() => ({
  library: vi.fn(),
  rescan: vi.fn(),
  importTracks: vi.fn(),
  pickFolder: vi.fn(),
  pickAudioFiles: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  bgmApi: {
    library: mocks.library,
    rescan: mocks.rescan,
    importTracks: mocks.importTracks,
  },
  pickFolder: mocks.pickFolder,
  pickAudioFiles: mocks.pickAudioFiles,
  mediaUrl: (path: string) => path,
}));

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
    observe(): void {
      // jsdom 不做布局，尺寸观察交给真浏览器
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
  vi.clearAllMocks();
  mocks.library.mockResolvedValue({ groups: [], tracks: [] });
  mocks.pickFolder.mockResolvedValue(null);
  mocks.pickAudioFiles.mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
});

async function openImportModal(): Promise<void> {
  render(
    <MemoryRouter>
      <BgmLibrary />
    </MemoryRouter>,
  );
  await screen.findByText(/曲库为空/);
  fireEvent.click(screen.getByRole('button', { name: /导入音乐/ }));
  expect(await screen.findByRole('dialog')).toBeTruthy();
}

describe('BgmLibrary 导入弹窗', () => {
  it('选文件夹后按当前情绪导入，成功后刷新曲库', async () => {
    mocks.pickFolder.mockResolvedValue('D:/music/incoming');
    mocks.importTracks.mockResolvedValue({
      emotion: 'default',
      total: 1,
      imported: [{ file: 'D:/data/bgm/default/default_01.wav', name: 'default_01.wav', duration_s: 1.2 }],
      skipped: [],
    });

    await openImportModal();

    const start = screen.getByRole('button', { name: /开始导入/ });
    expect(start.hasAttribute('disabled')).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /选择文件夹/ }));
    expect(await screen.findByText('已选 1 项')).toBeTruthy();
    expect(start.hasAttribute('disabled')).toBe(false);

    fireEvent.click(start);

    await waitFor(() => {
      expect(mocks.importTracks).toHaveBeenCalledWith({
        paths: ['D:/music/incoming'],
        emotion: 'default',
      });
    });
    expect(await screen.findByText('成功导入 1 首')).toBeTruthy();
    await waitFor(() => {
      expect(mocks.library.mock.calls.length).toBeGreaterThanOrEqual(2);
    });
  });

  it('多选音频文件时显示数量，并逐首展示跳过原因', async () => {
    mocks.pickAudioFiles.mockResolvedValue(['D:/a.wav', 'D:/b.wav']);
    mocks.importTracks.mockResolvedValue({
      emotion: 'default',
      total: 0,
      imported: [],
      skipped: [{ source: 'D:/b.wav', reason: '时长测量失败，未入库：坏文件' }],
    });

    await openImportModal();

    fireEvent.click(screen.getByRole('button', { name: /选择音频文件/ }));
    expect(await screen.findByText('已选 2 项')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /开始导入/ }));

    expect(await screen.findByText('没有文件被导入')).toBeTruthy();
    expect(screen.getByText(/时长测量失败/)).toBeTruthy();
    // 全部失败时不触发刷新（没有新曲目）
    expect(mocks.library.mock.calls.length).toBe(1);
  });

  it('取消选择后不能开始导入', async () => {
    await openImportModal();
    fireEvent.click(screen.getByRole('button', { name: /选择文件夹/ }));
    // pickFolder 默认 resolve(null)：保持未选择
    await waitFor(() => {
      const start = screen.getByRole('button', { name: /开始导入/ });
      expect(start.hasAttribute('disabled')).toBe(true);
    });
    expect(mocks.importTracks).not.toHaveBeenCalled();
  });
});
