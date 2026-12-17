// @vitest-environment jsdom
/** 首启三步：ASR 步一键装齐 audio.cpp + MOSS 识别模型；组件静态面与发起转发。 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import type { ModelInfo } from '@dramaclip/protocol';
import { OnboardingSteps } from '../OnboardingSteps';

const download = vi.hoisted(() => vi.fn());
const runtimeStatus = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  audiocppRuntimeApi: {
    status: (...a: unknown[]): unknown => runtimeStatus(...a),
    install: vi.fn(() => Promise.resolve({ job_id: 'rt1' })),
  },
  jobsApi: {
    get: vi.fn(() => Promise.resolve({ job: { status: 'completed', progress: 100, label: '' } })),
    list: vi.fn(() => Promise.resolve({ jobs: [] })),
    cancel: vi.fn(),
  },
  modelsApi: {
    download: (modelId: string, source?: string): unknown => download(modelId, source),
    list: vi.fn(() => Promise.resolve([])),
  },
}));

afterEach(() => {
  cleanup();
  download.mockClear();
  runtimeStatus.mockReset();
});

function model(modelId: string, status: string): ModelInfo {
  return {
    model_id: modelId,
    kind: 'asr',
    engine: 'audiocpp',
    repo_id: '',
    name: 'MOSS 识别',
    required: true,
    status,
    engine_ready: true,
  };
}

function wrapper({ children }: { children: ReactNode }): ReactNode {
  return <AntdApp><MemoryRouter>{children}</MemoryRouter></AntdApp>;
}

function renderSteps(models: ModelInfo[] | null, llmBaseUrl = '') {
  const onModelsChanged = vi.fn();
  const view = render(
    <OnboardingSteps models={models} llmBaseUrl={llmBaseUrl} onModelsChanged={onModelsChanged} />,
    { wrapper },
  );
  return { ...view, onModelsChanged };
}

describe('OnboardingSteps', () => {
  it('清单未回（null）：回退去下载跳转，一键入口不出现', () => {
    renderSteps(null);
    expect(screen.getByText('去下载')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /一键装齐/ })).toBeNull();
    expect(screen.getByText('去配置')).toBeTruthy();
  });

  it('MOSS 未装：呈现一键装齐入口，不再跳引擎中心', () => {
    renderSteps([model('audiocpp-moss-asr', 'not_installed')]);
    expect(screen.getByText('一键装齐（audio.cpp + MOSS 识别模型）')).toBeTruthy();
    expect(screen.queryByText('去下载')).toBeNull();
  });

  it('点一键装齐：运行时已就绪后以 MOSS 模型发起下载', async () => {
    runtimeStatus.mockResolvedValue({ installed: true, variant: 'cuda124', dir: 'C:/rt' });
    download.mockResolvedValue({ job_id: 'd1' });
    renderSteps([model('audiocpp-moss-asr', 'not_installed')]);
    screen.getByText('一键装齐（audio.cpp + MOSS 识别模型）').click();
    await waitFor(() => {
      expect(download).toHaveBeenCalledWith('audiocpp-moss-asr', undefined);
    });
  });

  it('MOSS 已装：这步已完成——打勾且不再给入口', () => {
    renderSteps([model('audiocpp-moss-asr', 'installed')]);
    expect(screen.queryByRole('button', { name: /一键装齐/ })).toBeNull();
    expect(screen.queryByText('去下载')).toBeNull();
  });

  it('LLM 已配：不再给「去配置」', () => {
    renderSteps(null, 'https://dashscope.example/compatible-mode/v1');
    expect(screen.queryByText('去配置')).toBeNull();
    expect(screen.getByText('去下载')).toBeTruthy();
  });

  it('已装内置 CPU 版且检测到显卡：首页引导只提示升级入口', async () => {
    runtimeStatus.mockResolvedValue({
      installed: true, variant: 'cpu', recommended_variant: 'cuda133',
    });
    renderSteps([model('audiocpp-moss-asr', 'installed')]);
    expect(await screen.findByText(/检测到显卡/)).toBeTruthy();
    expect(screen.getByRole('link', { name: '去运行环境升级' })).toBeTruthy();
  });
});