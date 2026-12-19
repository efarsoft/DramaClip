// @vitest-environment jsdom
/**
 * 配乐引擎页的云端边界：本地 / 云端分段只负责模型与端点配置；
 * 生成表单已迁到资源库 BGM 抽屉，这里不再出现提交动作。启用云端时本地段给切回入口。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { MusicTab } from '../MusicTab';
import type { DomainTabProps } from '../EnginesPage';

const mocks = vi.hoisted(() => ({
  enableLocal: vi.fn<(...args: unknown[]) => Promise<{ ok: boolean }>>(() =>
    Promise.resolve({ ok: true }),
  ),
}));

vi.mock('../../../services/client', () => ({
  bgmApi: {
    rescan: vi.fn(() => Promise.resolve({ tracks: 0 })),
    library: vi.fn(() => Promise.resolve({ groups: [], tracks: [] })),
    runtimeStatus: vi.fn(() => Promise.resolve({
      installed: true, dir: 'D:/models/music', torch_variant: 'cpu',
    })),
  },
  mediaUrl: (path: string) => path,
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({
      configs: [{
        id: 'c1',
        domain: 'music_cloud',
        name: 'Fun-Music 云端',
        base_url: 'https://ws.cn-beijing.maas.aliyuncs.com',
        model: 'fun-music-v1',
        enabled: 1,
        api_key_masked: 'sk-***',
      }],
    })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
    enableLocal: (...args: unknown[]) => mocks.enableLocal(...args),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
  },
  modelsApi: {
    sources: vi.fn(() => Promise.resolve([])),
    download: vi.fn(() => Promise.resolve({ job_id: 'j1' })),
  },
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
      // jsdom 不做布局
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

const noop = (): void => {
  // 界面接线测试不落库
};

const props = {
  models: [],
  imported: [],
  importError: '',
  settings: {},
  reports: new Map(),
  machine: {},
  onSave: noop,
  onChanged: noop,
  onVerify: noop,
  onForget: noop,
  onImport: noop,
} as unknown as DomainTabProps;

function wrapper({ children }: { children: ReactNode }): ReactNode {
  return <AntdApp>{children}</AntdApp>;
}

afterEach(() => {
  cleanup();
  mocks.enableLocal.mockClear();
});

describe('配乐引擎页 · 本地/云端配置分段', () => {
  it('切到云端段给出端点配置与外发告知，但不渲染生成表单', async () => {
    render(<MusicTab domain={props} />, { wrapper });
    fireEvent.click(screen.getByText('云端配置'));

    expect(await screen.findByText('Fun-Music 云端')).toBeTruthy();
    expect(screen.getByText('云端外发与计费')).toBeTruthy();
    expect(screen.getByText(/不上传剧集视频、音频或歌词/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '提交生成' })).toBeNull();
  });

  it('云端启用时本地段提示链路在云端，并可一键切回本地', async () => {
    render(<MusicTab domain={props} />, { wrapper });

    expect(await screen.findByText(/云端配乐「Fun-Music 云端」已启用/)).toBeTruthy();
    const back = screen.getByRole('button', { name: '切回本地' });
    fireEvent.click(back);
    await waitFor(() => {
      expect(mocks.enableLocal).toHaveBeenCalledTimes(1);
    });
  });
});
