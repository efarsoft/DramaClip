// @vitest-environment jsdom
/**
 * 配乐页必须自己回答「我该下哪几个」：ACE-Step 四件套分成必需/可选，
 * 缺件时给一条带顺序的动作（先运行环境、再必需模型），装齐后横幅消失。
 *
 * 背景：四行模型平铺了几个月，每行都只有一个下载按钮，用户进来先问的就是
 * 「这些是不是都要下」。清单里只有 acestep-lm-06b 是可选件，靠名字里的
 * 「（可选）」暗示——界面不能把这件事交给用户去读名字。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { MusicTab } from '../MusicTab';
import type { DomainTabProps } from '../EnginesPage';

const mocks = vi.hoisted(() => ({
  install: vi.fn(() => Promise.resolve({ job_id: 'job-env' })),
  download: vi.fn((modelId: string) => Promise.resolve({ job_id: `job-${modelId}` })),
  runtimeInstalled: { value: false },
}));

vi.mock('../../../services/client', () => ({
  bgmApi: {
    generate: vi.fn(() => Promise.resolve({ job_id: 'job-1' })),
    rescan: vi.fn(() => Promise.resolve({ tracks: 0 })),
    library: vi.fn(() => Promise.resolve({ groups: [], tracks: [] })),
    runtimeStatus: vi.fn(() => Promise.resolve({
      installed: mocks.runtimeInstalled.value,
      dir: 'D:/models/music',
      torch_variant: 'cpu',
    })),
  },
  mediaUrl: (path: string) => path,
  musicRuntimeApi: { install: () => mocks.install() },
  modelsApi: {
    sources: vi.fn(() => Promise.resolve([])),
    download: (modelId: string) => mocks.download(modelId),
  },
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: [] })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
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
    model_id: 'm',
    kind: 'music',
    engine: 'acestep',
    repo_id: '',
    name: 'm',
    required: false,
    status: 'not_installed',
    engine_ready: true,
    ...over,
  } as unknown as ModelInfo;
}

const REQUIRED_THREE = [
  musicModel({
    model_id: 'acestep-v15',
    name: 'ACE-Step v1.5 DiT（BGM 生成主模型）',
    required: true,
    size_label: '~4.8GB',
    status: 'not_installed',
  }),
  musicModel({
    model_id: 'acestep-v15-vae',
    name: 'ACE-Step v1.5 VAE（音频解码器）',
    required: true,
    size_label: '~337MB',
    status: 'installed',
  }),
  musicModel({
    model_id: 'acestep-text-encoder',
    name: 'ACE-Step 文本编码器（Qwen3-Embedding 0.6B）',
    required: true,
    size_label: '~1.2GB',
    status: 'not_installed',
  }),
];

const OPTIONAL_LM = musicModel({
  model_id: 'acestep-lm-06b',
  name: 'ACE-Step LM 0.6B（生成质量增强，可选）',
  size_label: '~1.4GB',
});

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
    mocks.install.mockClear();
    mocks.download.mockClear();
  });

  it('缺 2 件模型 + 运行环境时，说清缺什么、缺多少，并按顺序提交', async () => {
    mocks.runtimeInstalled.value = false;
    render(<MusicTab domain={domainWith([...REQUIRED_THREE, OPTIONAL_LM])} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText(/本地 BGM 还差 3 项，补齐即可生成/)).toBeTruthy();
    });
    // 必需/可可选分开列，可选件不进按钮
    expect(screen.getByText('必需（3 件）')).toBeTruthy();
    expect(screen.getByText('可选增强')).toBeTruthy();
    expect(screen.getByText(/② 必需模型：1\/3 件已装/)).toBeTruthy();
    expect(screen.getByText(/③ 可选增强：0\/1 件（不装也能生成）/)).toBeTruthy();
    // 体积只算缺的两件（4.8GB + 1.2GB）
    expect(screen.getByText(/约 6\.0GB/)).toBeTruthy();

    fireEvent.click(screen.getByText('安装环境并下载缺的模型'));

    await waitFor(() => {
      expect(mocks.install).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(mocks.download).toHaveBeenCalledTimes(2);
    });
    expect(mocks.download.mock.calls.map((call) => call[0])).toEqual([
      'acestep-v15',
      'acestep-text-encoder',
    ]);
    expect(await screen.findByText(/已提交 3 个安装任务/)).toBeTruthy();
  });

  it('运行环境就绪时只报模型缺项，按钮只说下载', async () => {
    mocks.runtimeInstalled.value = true;
    render(<MusicTab domain={domainWith(REQUIRED_THREE)} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText(/本地 BGM 还差 2 项/)).toBeTruthy();
    });
    expect(screen.getByText(/① 运行环境：已就绪/)).toBeTruthy();
    expect(screen.getByText('下载缺的模型')).toBeTruthy();
  });

  it('全部装齐后清单消失，只剩必需/可选两组资产', async () => {
    mocks.runtimeInstalled.value = true;
    const installed = [...REQUIRED_THREE, OPTIONAL_LM].map((model) => ({
      ...model,
      status: 'installed',
    }));
    render(<MusicTab domain={domainWith(installed)} />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText('必需（3 件）')).toBeTruthy();
    });
    expect(screen.queryByText(/本地 BGM 还差/)).toBeNull();
    expect(screen.queryByText('下载缺的模型')).toBeNull();
  });
});
