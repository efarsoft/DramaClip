// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { audiocppRuntimeApi, jobsApi } from '../../../services/client';
import { useUiStore } from '../../../stores/ui';
import { AudiocppRuntimeSlot } from '../AudiocppRuntimeSlot';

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

vi.mock('../../../services/client', () => ({
  jobsApi: { get: vi.fn(() => Promise.resolve({ job: jobInfo({}) })) },
  audiocppRuntimeApi: {
    status: vi.fn(() => Promise.resolve({ installed: false, exe: '', tag: '', variant: '', files: [] })),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-audiocpp' })),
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

  it('探测失败显示状态未知，不冒充未安装', async () => {
    vi.mocked(audiocppRuntimeApi.status).mockRejectedValue(new Error('服务掉线'));
    render(<AudiocppRuntimeSlot />);
    await waitFor(() => {
      expect(screen.getByText(/状态未知/)).toBeTruthy();
    });
    expect(screen.queryByRole('button', { name: /下载运行时/ })).toBeNull();
  });
});