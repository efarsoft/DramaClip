// @vitest-environment jsdom
/** 配乐页只列 audio.cpp q8 模型；缺运行时或模型时给一条可执行补齐动作。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { MusicTab } from '../MusicTab';
import type { DomainTabProps } from '../EnginesPage';

const mocks = vi.hoisted(() => ({
  download: vi.fn((modelId: string) => Promise.resolve({ job_id: `job-${modelId}` })),
  generate: vi.fn<(request: unknown) => Promise<{ job_id: string }>>(() => Promise.resolve({ job_id: 'job-1' })),
  runtimeInstalled: { value: false },
}));

vi.mock('../../../services/client', () => ({
  bgmApi: {
    generate: (request: unknown) => mocks.generate(request),
    rescan: vi.fn(() => Promise.resolve({ tracks: 0 })),
    library: vi.fn(() => Promise.resolve({ groups: [], tracks: [] })),
    runtimeStatus: vi.fn(() => Promise.resolve({
      installed: mocks.runtimeInstalled.value,
      dir: 'D:/tools/audio.cpp',
      torch_variant: 'audio.cpp',
    })),
  },
  mediaUrl: (path: string) => path,
  modelsApi: {
    sources: vi.fn(() => Promise.resolve([])),
    download: (modelId: string) => mocks.download(modelId),
  },
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: [] })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({ ok: true })),
    enableLocal: vi.fn(() => Promise.resolve({ ok: true })),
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

const noop = (): void => {
  // 界面接线测试不落库
};

function musicModel(over: Partial<ModelInfo>): ModelInfo {
  return {
    model_id: 'audiocpp-ace-step',
    kind: 'music',
    engine: 'audiocpp',
    repo_id: '',
    name: 'ACE-Step 1.5 Turbo Q8 GGUF（本地配乐）',
    required: true,
    status: 'not_installed',
    engine_ready: true,
    size_label: '~5.8GB',
    ...over,
  };
}

function domainWith(models: readonly ModelInfo[]): DomainTabProps {
  return {
    models,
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
}

function wrapper({ children }: { children: ReactNode }): ReactNode {
  return <AntdApp>{children}</AntdApp>;
}

describe('配乐页的就位清单', () => {
  afterEach(() => {
    cleanup();
    mocks.download.mockClear();
  });

  it('缺运行环境和 q8 模型时给统一落点，模型下载仍可独立提交', async () => {
    mocks.runtimeInstalled.value = false;
    render(<MusicTab domain={domainWith([musicModel({})])} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText(/本地 BGM 还差 2 项，补齐即可生成/)).toBeTruthy();
    });
    expect(screen.getByText('必需（1 件）')).toBeTruthy();
    expect(screen.getByText(/② 必需模型：0\/1 件已装/)).toBeTruthy();
    expect(screen.getAllByText(/约 5\.8GB/).length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: '去运行环境处理' })).toBeTruthy();

    fireEvent.click(screen.getByText('下载缺的模型'));

    await waitFor(() => {
      expect(mocks.download).toHaveBeenCalledTimes(1);
    });
    expect(mocks.download).toHaveBeenCalledWith('audiocpp-ace-step');
  });

  it('运行环境就绪时只报 q8 模型缺项', async () => {
    mocks.runtimeInstalled.value = true;
    render(<MusicTab domain={domainWith([musicModel({})])} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText(/本地 BGM 还差 1 项/)).toBeTruthy();
    });
    expect(screen.getByText(/① 运行环境：已就绪/)).toBeTruthy();
  });

  it('全部装齐后清单消失，只留 q8 资产', async () => {
    mocks.runtimeInstalled.value = true;
    render(<MusicTab domain={domainWith([musicModel({ status: 'installed' })])} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText('必需（1 件）')).toBeTruthy();
    });
    expect(screen.queryByText(/本地 BGM 还差/)).toBeNull();
    expect(screen.queryByText('下载缺的模型')).toBeNull();
  });

  it('BF16 作为可选档位分组展示（精度选择与提交已随生成移到资源库抽屉）', async () => {
    mocks.runtimeInstalled.value = true;
    render(
      <MusicTab
        domain={domainWith([
          musicModel({ status: 'installed' }),
          musicModel({
            model_id: 'audiocpp-ace-step-bf16',
            name: 'ACE-Step 1.5 Turbo BF16 GGUF（本地配乐·高精度可选）',
            required: false,
            status: 'not_installed',
            size_label: '~9.4GB',
          }),
        ])}
      />,
      { wrapper },
    );

    await waitFor(() => {
      expect(screen.getByText('可选档位')).toBeTruthy();
    });
    expect(screen.getByText(/高精度可选/)).toBeTruthy();
    // 生成表单不在引擎中心：不再有提交按钮与精度下拉。
    expect(screen.queryByText('提交生成')).toBeNull();
    expect(screen.queryByLabelText('配乐模型精度')).toBeNull();
  });

  it('本地段给出唯一的资源库生成深链入口', async () => {
    mocks.runtimeInstalled.value = true;
    render(<MusicTab domain={domainWith([musicModel({ status: 'installed' })])} />, { wrapper });

    const cta = await screen.findByRole('button', { name: '去资源库生成' });
    fireEvent.click(cta);
    expect(window.location.hash).toContain('/assets/bgm?generate=1');
  });
});
