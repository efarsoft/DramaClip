// @vitest-environment jsdom
/**
 * 配乐页的云端入口必须真的能切出来：本地段只给 ACE-Step，云端段给配置与
 * Fun-Music 生成面板；没有云端配置时生成按钮不可点。这里只验界面接线，
 * 不验云端计费调用（那需要真 Workspace 与密钥）。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { MusicTab } from '../MusicTab';
import type { DomainTabProps } from '../EnginesPage';

vi.mock('../../../services/client', () => ({
  bgmApi: {
    generate: vi.fn(() => Promise.resolve({ job_id: 'job-1' })),
    rescan: vi.fn(() => Promise.resolve({ tracks: 0 })),
    library: vi.fn(() => Promise.resolve({ groups: [], tracks: [] })),
    runtimeStatus: vi.fn(() => Promise.resolve({
      installed: true, dir: 'D:/models/music', torch_variant: 'cpu',
    })),
  },
  mediaUrl: (path: string) => path,
  musicRuntimeApi: { install: vi.fn(() => Promise.resolve({ job_id: 'job-2' })) },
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
    enableLocal: vi.fn(() => Promise.resolve({ ok: true })),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
  },
  modelsApi: { sources: vi.fn(() => Promise.resolve([])) },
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
  reports: {},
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

describe('配乐页的本地/云端切换', () => {
  afterEach(cleanup);

  it('切到云端段后给出 Fun-Music 生成面板与已启用云端模型，且不再显示本地运行环境', async () => {
    render(<MusicTab domain={props} />, { wrapper });
    fireEvent.click(screen.getByText('云端配置'));
    expect(await screen.findByText('生成 BGM（云端 Fun-Music）')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText(/云端模型：Fun-Music 云端/)).toBeTruthy();
    });
    expect(screen.queryByText(/运行环境就绪（torch cpu）/)).toBeNull();
    expect(screen.getByText('生成入库')).toBeTruthy();
    expect(screen.getByText(/云端只接收风格描述与纯器乐开关/)).toBeTruthy();
    expect(screen.getByText(/不上传剧集视频、音频或歌词/)).toBeTruthy();
  });

  it('云端配置启用时本地段不冒充 ACE-Step：禁用生成并给出切回本地', async () => {
    render(<MusicTab domain={props} />, { wrapper });
    await waitFor(() => {
      expect(screen.getByText(/云端配置启用中/)).toBeTruthy();
    });
    const generate = screen.getByText('生成入库').closest('button');
    expect(generate?.hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('切回本地')).toBeTruthy();
  });
});
