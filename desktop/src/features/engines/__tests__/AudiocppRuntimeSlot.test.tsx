// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { audiocppRuntimeApi, jobsApi } from '../../../services/client';
import { useUiStore } from '../../../stores/ui';
import { AudiocppRuntimeSlot } from '../AudiocppRuntimeSlot';

globalThis.ResizeObserver = class {
  observe = vi.fn();

  unobserve = vi.fn();

  disconnect = vi.fn();
};

const jobInfo = (over: Partial<JobInfo>): JobInfo => ({
  id: 'j-audiocpp',
  type: 'audiocpp_runtime',
  ref_id: null,
  status: 'running',
  progress: 0,
  created_at: 0,
  updated_at: 0,
  ...over,
});

const installed = (variant: string, recommended: string) => ({
  installed: true, exe: 'D:/data/tools/audio.cpp/audiocpp_server.exe',
  tag: 'v-test', variant, files: [], recommended_variant: recommended,
});

vi.mock('../../../services/client', () => ({
  pickFolder: vi.fn(() => Promise.resolve('D:/offline/audio.cpp')),
  jobsApi: { get: vi.fn(() => Promise.resolve({ job: jobInfo({}) })) },
  audiocppRuntimeApi: {
    status: vi.fn(() => Promise.resolve({ installed: false, exe: '', tag: '', variant: '', files: [] })),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-audiocpp' })),
    importLocal: vi.fn(() => Promise.resolve({
      dir: 'D:/data/tools/audio.cpp', variant: 'cpu', tag: 'v-test', variant_reason: '从本地离线包导入',
    })),
  },
}));

describe('AudiocppRuntimeSlot', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUiStore.setState({ serviceState: 'ready' });
  });
  afterEach(() => {
    cleanup();
  });

  it('未安装时给下载入口，点击起作业并轮询', async () => {
    render(<AudiocppRuntimeSlot />);
    const button = await screen.findByRole('button', { name: /下载运行时/ });
    fireEvent.click(button);
    expect(audiocppRuntimeApi.install).toHaveBeenCalledTimes(1);
    await waitFor(
      () => {
        expect(jobsApi.get).toHaveBeenCalledWith('j-audiocpp');
      },
      { timeout: 4500 },
    );
  });

  it('作业失败保留失败原因并给重试入口', async () => {
    vi.mocked(jobsApi.get).mockResolvedValue({
      job: jobInfo({ status: 'failed', error: '下载源不可用' }),
    });
    render(<AudiocppRuntimeSlot />);
    fireEvent.click(await screen.findByRole('button', { name: /下载运行时/ }));
    await waitFor(
      () => {
        expect(screen.getByText(/安装失败：下载源不可用/)).toBeTruthy();
      },
      { timeout: 4500 },
    );
    expect(screen.getByRole('button', { name: /重试下载/ })).toBeTruthy();
  });

  it('未安装时同时展示网盘离线包入口与提取码', async () => {
    render(<AudiocppRuntimeSlot />);
    const quark = await screen.findByRole('link', { name: '夸克网盘' });
    expect(quark.getAttribute('href')).toBe('https://pan.quark.cn/s/394acc57fdfa');
    expect(screen.getByText(/提取码 KJXN/)).toBeTruthy();
    const baidu = screen.getByRole('link', { name: '百度网盘' });
    expect(baidu.getAttribute('href')).toBe('https://pan.baidu.com/s/1ZgZv9nahcA4UQQrSLGy1zg?pwd=pvsf');
    expect(screen.getByText(/提取码 pvsf/)).toBeTruthy();
  });

  it('从本地离线包导入：选定目录后调 RPC，失败原话常驻', async () => {
    render(<AudiocppRuntimeSlot />);
    fireEvent.click(await screen.findByRole('button', { name: /从本地离线包导入/ }));
    await waitFor(() => {
      expect(audiocppRuntimeApi.importLocal).toHaveBeenCalledWith('D:/offline/audio.cpp');
    });
    cleanup();
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue({ installed: false, exe: '', tag: '', variant: '', files: [] });
    vi.mocked(audiocppRuntimeApi.importLocal).mockRejectedValueOnce(new Error('当前机器应使用 cpu，你选择的是 vulkan'));
    render(<AudiocppRuntimeSlot />);
    fireEvent.click(await screen.findByRole('button', { name: /从本地离线包导入/ }));
    expect(await screen.findByText(/本地导入失败：当前机器应使用 cpu/)).toBeTruthy();
  });

  it('探测失败显示状态未知，不冒充未安装', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockRejectedValue(new Error('服务掉线'));
    render(<AudiocppRuntimeSlot />);
    await waitFor(() => {
      expect(screen.getByText(/状态未知/)).toBeTruthy();
    });
    expect(screen.queryByRole('button', { name: /下载运行时/ })).toBeNull();
  });

  it('内置 CPU 基础版在显卡机器上显示升级入口', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue({
      installed: true, exe: 'D:/data/tools/audio.cpp/audiocpp_server.exe',
      tag: 'v-test', variant: 'cpu', files: [], recommended_variant: 'cuda133',
    });
    render(<AudiocppRuntimeSlot showInstalled />);
    const button = await screen.findByRole('button', { name: /升级到 CUDA 13.3/ });
    expect(screen.getByText(/内置 CPU 基础版/)).toBeTruthy();
    fireEvent.click(button);
    expect(audiocppRuntimeApi.install).toHaveBeenCalledTimes(1);
  });

  it('已装变体与推荐变体不同时给切换入口（如 cuda124 → vulkan）', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue(installed('cuda124', 'vulkan'));
    render(<AudiocppRuntimeSlot showInstalled />);
    const button = await screen.findByRole('button', { name: /切换到 Vulkan/ });
    expect(screen.getByText(/已安装（CUDA 12\.4），可切换到 Vulkan/)).toBeTruthy();
    fireEvent.click(button);
    expect(audiocppRuntimeApi.install).toHaveBeenCalledTimes(1);
  });
});

describe('AudiocppRuntimeSlot · 已安装态', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUiStore.setState({ serviceState: 'ready' });
  });
  afterEach(() => {
    cleanup();
  });

  it('GPU 变体即使仍是推荐档，也能二次确认后换装 CPU 兼容版', async () => {
    // 崩溃场景：推荐档仍是当前 vulkan（没有可切换的加速档），但需要手动退回 CPU 构建。
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue({
      installed: true,
      exe: 'D:/data/tools/audio.cpp/audiocpp_server.exe',
      tag: 'v-test',
      variant: 'vulkan',
      files: [],
      recommended_variant: 'vulkan',
    });
    render(<AudiocppRuntimeSlot showInstalled />);

    fireEvent.click(await screen.findByRole('button', { name: /CPU 兼容版/ }));
    const confirm = await screen.findByRole('button', { name: '换装 CPU 版' });
    fireEvent.click(confirm);

    await waitFor(() => {
      expect(audiocppRuntimeApi.install).toHaveBeenCalledWith('cpu');
    });
  });

  it('已安装时也提供「从本地离线包导入」入口，并标明网盘目录与需下载归档', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue({
      ...installed('vulkan', 'vulkan'),
      target_version: 'v0.9.8-mr3-acemusic',
      target_files: ['audio-v0.9.8-mr3-acemusic-bin-windows-x64-vulkan.zip'],
    });
    render(<AudiocppRuntimeSlot showInstalled />);
    expect(await screen.findByText(/audio\.cpp \/ vulkan/)).toBeTruthy();
    expect(screen.getByText(/bin-windows-x64-vulkan\.zip/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /从本地离线包导入/ }));
    await waitFor(() => {
      expect(audiocppRuntimeApi.importLocal).toHaveBeenCalledWith('D:/offline/audio.cpp');
    });
  });

  it('已装 CPU 变体时不再显示 CPU 换装入口', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockResolvedValue(installed('cpu', 'cpu'));
    render(<AudiocppRuntimeSlot showInstalled />);
    await screen.findByText(/语音运行时已安装（CPU）/);
    expect(screen.queryByRole('button', { name: /CPU 兼容版/ })).toBeNull();
  });
});
