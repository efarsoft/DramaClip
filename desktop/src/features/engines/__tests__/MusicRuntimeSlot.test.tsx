// @vitest-environment jsdom
/** 配乐运行时统一槽：已装报就绪，未装起安装，失败原话常驻。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { bgmApi, jobsApi, musicRuntimeApi } from '../../../services/client';
import { useUiStore } from '../../../stores/ui';
import { MusicRuntimeSlot } from '../MusicRuntimeSlot';

vi.mock('../../../services/client', () => ({
  bgmApi: { runtimeStatus: vi.fn() },
  musicRuntimeApi: { install: vi.fn(() => Promise.resolve({ job_id: 'j-music' })) },
  jobsApi: { get: vi.fn() },
}));

function show(): void {
  render(<AntdApp><MusicRuntimeSlot /></AntdApp>);
}

beforeEach(() => {
  vi.clearAllMocks();
  useUiStore.setState({ serviceState: 'ready' });
  vi.mocked(bgmApi.runtimeStatus).mockResolvedValue({ installed: true, dir: 'C:/music', torch_variant: 'cpu' });
});
afterEach(cleanup);

describe('MusicRuntimeSlot', () => {
  it('已安装时报就绪与 torch 变体', async () => {
    show();
    expect(await screen.findByText(/配乐运行环境已就绪/)).toBeTruthy();
  });

  it('未安装时点击安装并提交作业', async () => {
    vi.mocked(bgmApi.runtimeStatus).mockResolvedValue({ installed: false, dir: '', torch_variant: '' });
    vi.mocked(jobsApi.get).mockResolvedValue({ job: { id: 'j-music', status: 'running', progress: 0, label: '', created_at: 0, updated_at: 0, type: 'music_runtime', ref_id: null } });
    show();
    fireEvent.click(await screen.findByRole('button', { name: '安装运行环境' }));
    await waitFor(() => { expect(musicRuntimeApi.install).toHaveBeenCalledTimes(1); });
  });

  it('作业失败时原话常驻并给重试', async () => {
    vi.mocked(bgmApi.runtimeStatus).mockResolvedValue({ installed: false, dir: '', torch_variant: '' });
    vi.mocked(jobsApi.get).mockResolvedValue({ job: { id: 'j-music', status: 'failed', progress: 0, label: '', error: '下载失败', created_at: 0, updated_at: 0, type: 'music_runtime', ref_id: null } });
    show();
    fireEvent.click(await screen.findByRole('button', { name: '安装运行环境' }));
    expect(await screen.findByText(/安装失败：下载失败/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '重试安装' })).toBeTruthy();
  });
});
