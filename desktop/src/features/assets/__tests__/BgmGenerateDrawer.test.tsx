// @vitest-environment jsdom
/**
 * BGM 生成抽屉从引擎中心迁到资源库后的行为合同：
 * 本地按精度 / 时长提交；云端启用时走云端参数并给外发告知；可切回本地端点。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { BgmGenerateDrawer } from '../BgmGenerateDrawer';

const mocks = vi.hoisted(() => ({
  generate: vi.fn<(request: unknown) => Promise<{ job_id: string }>>(() =>
    Promise.resolve({ job_id: 'job-1' }),
  ),
  enableLocal: vi.fn<(...args: unknown[]) => Promise<{ ok: boolean }>>(() =>
    Promise.resolve({ ok: true }),
  ),
  configs: [] as Record<string, unknown>[],
  models: [] as Record<string, unknown>[],
  runtimeInstalled: true,
}));

vi.mock('../../../services/client', () => ({
  bgmApi: {
    generate: (req: unknown) => mocks.generate(req),
    runtimeStatus: vi.fn(() =>
      Promise.resolve({
        installed: mocks.runtimeInstalled,
        dir: 'D:/models/music',
        torch_variant: 'cpu',
      }),
    ),
  },
  modelsApi: {
    list: vi.fn(() => Promise.resolve(mocks.models)),
  },
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: mocks.configs })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
    enableLocal: (...args: unknown[]) => mocks.enableLocal(...args),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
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

function renderDrawer(): void {
  render(
    <AntdApp>
      <BgmGenerateDrawer open onClose={() => undefined} />
    </AntdApp>,
  );
}

afterEach(() => {
  cleanup();
  mocks.generate.mockClear();
  mocks.enableLocal.mockClear();
  mocks.configs = [];
  mocks.models = [];
  mocks.runtimeInstalled = true;
});

describe('资源库 BGM 生成抽屉 · 本地链路', () => {
  it('默认 Q8 / 120s / 当前情绪提交，参数走 bgm.generate', async () => {
    renderDrawer();
    await screen.findByText('本地运行环境就绪');

    fireEvent.click(screen.getByRole('button', { name: /提交生成/ }));

    await waitFor(() => {
      expect(mocks.generate).toHaveBeenCalledTimes(1);
    });
    expect(mocks.generate.mock.calls[0]?.[0]).toMatchObject({
      emotions: ['default'],
      per_emotion: 1,
      duration_s: 120,
      precision: 'q8',
    });
  });

  it('BF16 已下载后可选择并随请求提交', async () => {
    mocks.models = [
      { model_id: 'audiocpp-ace-step-bf16', status: 'installed' },
    ];
    renderDrawer();
    await screen.findByText('本地运行环境就绪');

    fireEvent.mouseDown(screen.getByLabelText('配乐模型精度'));
    fireEvent.click(await screen.findByText('BF16（高精度）'));
    fireEvent.click(screen.getByRole('button', { name: /提交生成/ }));

    await waitFor(() => {
      expect(mocks.generate).toHaveBeenCalledWith(
        expect.objectContaining({ precision: 'bf16' }),
      );
    });
  });
});

describe('资源库 BGM 生成抽屉 · 云端链路', () => {
  it('启用云端配置时展示云端模型与外发告知，提交不带本地精度，并可切回本地', async () => {
    mocks.configs = [
      {
        id: 'c1',
        domain: 'music_cloud',
        name: 'Fun-Music 云端',
        base_url: 'https://example.com',
        model: 'fun-music-v1',
        enabled: 1,
        api_key_masked: 'sk-***',
      },
    ];
    renderDrawer();

    expect(await screen.findByText(/云端模型：Fun-Music 云端/)).toBeTruthy();
    expect(screen.getByText('云端外发与计费')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /提交生成/ }));
    await waitFor(() => {
      expect(mocks.generate).toHaveBeenCalledTimes(1);
    });
    const request = mocks.generate.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(request).not.toHaveProperty('precision');

    fireEvent.click(screen.getByRole('button', { name: '切回本地' }));
    await waitFor(() => {
      expect(mocks.enableLocal).toHaveBeenCalledTimes(1);
    });
  });
});
