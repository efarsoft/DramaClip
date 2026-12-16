// @vitest-environment jsdom
/** 统一运行环境页的本地智能运行时槽：安装、修复、未知与作业终态。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { jobsApi, localRuntimeApi } from '../../../services/client';
import { useUiStore } from '../../../stores/ui';
import { LocalRuntimeSlot } from '../LocalRuntimeSlot';

const jobInfo = (over: Partial<JobInfo>): JobInfo => ({
  id: 'j-local', type: 'local_runtime_install', ref_id: null, status: 'running',
  progress: 0, created_at: 0, updated_at: 0, ...over,
});

vi.mock('../../../services/client', () => ({
  localRuntimeApi: {
    status: vi.fn(() => Promise.resolve({ installed: false, dir: '', torch_variant: 'unknown', groups: {} })),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-local' })),
  },
  jobsApi: { get: vi.fn(() => Promise.resolve({ job: jobInfo({}) })) },
}));

function show(): void {
  render(<AntdApp><LocalRuntimeSlot scope="all" /></AntdApp>);
}

describe('LocalRuntimeSlot · 统一运行环境', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUiStore.setState({ serviceState: 'ready' });
    vi.mocked(localRuntimeApi.status).mockResolvedValue({
      installed: false, dir: '', torch_variant: 'unknown', groups: {},
    });
  });
  afterEach(cleanup);

  it('未安装时给一键安装入口', async () => {
    show();
    expect(await screen.findByRole('button', { name: /安装运行环境/ })).toBeTruthy();
    expect(screen.getByText(/本地智能运行环境未安装/)).toBeTruthy();
  });

  it('依赖组齐全时只留修复入口，不常驻安装横幅', async () => {
    vi.mocked(localRuntimeApi.status).mockResolvedValue({
      installed: true, dir: 'C:/rt', torch_variant: 'cuda',
      groups: { indextts: true, funasr: true, kokoro: true, torch: true },
    });
    show();
    expect(await screen.findByRole('button', { name: /修复运行环境/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /安装运行环境/ })).toBeNull();
  });

  it('修复以 repair=true 重跑', async () => {
    vi.mocked(localRuntimeApi.status).mockResolvedValue({
      installed: true, dir: 'C:/rt', torch_variant: 'cuda',
      groups: { indextts: true, funasr: true, kokoro: true, torch: true },
    });
    show();
    fireEvent.click(await screen.findByRole('button', { name: /修复运行环境/ }));
    await waitFor(() => { expect(localRuntimeApi.install).toHaveBeenCalledWith(true); });
  });

  it('已装但缺组时给补装入口', async () => {
    vi.mocked(localRuntimeApi.status).mockResolvedValue({
      installed: true, dir: 'C:/rt', torch_variant: 'cpu',
      groups: { indextts: true, funasr: false, kokoro: true, torch: true },
    });
    show();
    expect(await screen.findByText(/待更新/)).toBeTruthy();
    expect(await screen.findByRole('button', { name: /安装运行环境/ })).toBeTruthy();
  });

  it('探测失败说未知并给重探，不冒充未安装', async () => {
    vi.mocked(localRuntimeApi.status).mockRejectedValue(new Error('sidecar 无响应'));
    show();
    expect(await screen.findByText(/状态未知：探测失败（sidecar 无响应）/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /重试探测/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /安装运行环境/ })).toBeNull();
  });

  it('启动安装被拒时原因常驻并给重试', async () => {
    vi.mocked(localRuntimeApi.install).mockRejectedValueOnce(new Error('磁盘只剩 200MB'));
    show();
    fireEvent.click(await screen.findByRole('button', { name: /安装运行环境/ }));
    expect(await screen.findByText(/启动安装失败：磁盘只剩 200MB/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /重试安装/ })).toBeTruthy();
  });

  it('作业失败时原话常驻并给重试', async () => {
    vi.mocked(jobsApi.get).mockResolvedValueOnce({ job: jobInfo({ status: 'failed', error: 'venv 创建失败' }) });
    show();
    fireEvent.click(await screen.findByRole('button', { name: /安装运行环境/ }));
    expect(await screen.findByText(/安装失败：venv 创建失败/, {}, { timeout: 8000 })).toBeTruthy();
    expect(screen.getByRole('button', { name: /重试安装/ })).toBeTruthy();
  }, 12000);

  it('作业取消时说已取消，不冒充失败', async () => {
    vi.mocked(jobsApi.get).mockResolvedValueOnce({ job: jobInfo({ status: 'cancelled' }) });
    show();
    fireEvent.click(await screen.findByRole('button', { name: /安装运行环境/ }));
    expect(await screen.findByText(/安装已取消/, {}, { timeout: 8000 })).toBeTruthy();
    expect(screen.queryByText(/安装失败/)).toBeNull();
    expect(screen.getByRole('button', { name: /重试安装/ })).toBeTruthy();
  }, 12000);
});
