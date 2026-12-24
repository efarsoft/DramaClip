/** 总览页·本机运行条件：显卡/内存/磁盘 + 本地视觉档位摘要，只读 system.recheck 的 health。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { DeviceProfile, HealthResult, ModelInfo } from '@dramaclip/protocol';
import { systemApi } from '../../../services/client';
import { MachinePanel } from '../MachinePanel';

vi.mock('../../../services/client', () => ({
  systemApi: {
    recheck: vi.fn(),
  },
}));

const PROFILE: DeviceProfile = {
  gpu_name: 'RTX 4060',
  gpu_vram_mb: 8188,
  gpu_vram_gb: 8,
  cuda: true,
  visual_backend: 'cuda',
  visual_ready: true,
  caps: ['local_visual_2b', 'local_visual_4b'],
  summary: 'NVIDIA RTX 4060 · 8GB · 本地视觉可用',
  cuda_runtime_installed: false,
};

const NVIDIA_HEALTH: HealthResult = {
  status: 'ok',
  uptime_s: 1,
  ffmpeg_version: '7.1',
  gpu_info: {
    ready: true,
    vendor: 'nvidia',
    name: 'RTX 4060',
    driver_version: '572.10',
    max_cuda_version: '12.8',
    memory_total_mb: 8188,
    compute_cap: '8.9',
  },
  ram_total_gb: 32,
  ram_free_gb: 16,
  disk_free_gb: 200,
  device_profile: PROFILE,
};

const AMD_HEALTH: HealthResult = {
  ...NVIDIA_HEALTH,
  gpu_info: {
    ready: true, vendor: 'amd', name: 'Radeon RX 6600', driver_version: '31.0.21006.1',
    max_cuda_version: '', memory_total_mb: 8188, compute_cap: '',
  },
  device_profile: { ...PROFILE, gpu_name: 'Radeon RX 6600', visual_backend: 'vulkan', caps: ['local_visual_2b'], summary: 'AMD · 8GB · 本地视觉可用' },
};

const NONE_HEALTH: HealthResult = {
  ...NVIDIA_HEALTH,
  gpu_info: {
    ready: true, vendor: 'none', name: '', driver_version: '',
    max_cuda_version: '', memory_total_mb: 0, compute_cap: '',
  },
  device_profile: { ...PROFILE, gpu_name: '', gpu_vram_mb: 0, gpu_vram_gb: 0, cuda: false, visual_backend: 'cpu', caps: [], summary: '未检测到独立显卡 · CPU 运行' },
};

const MODEL_4GB: ModelInfo = {
  model_id: 'm1', kind: 'asr', engine: 'audiocpp', repo_id: 'x/y',
  name: '本地识别', required: true, status: 'installed', size_label: '~4GB',
  engine_ready: true,
};

function renderPanel(health: HealthResult = NVIDIA_HEALTH, models: readonly ModelInfo[] = []): void {
  vi.mocked(systemApi.recheck).mockResolvedValue({ health });
  render(
    <MemoryRouter initialEntries={['/engines/overview']}>
      <Routes>
        <Route path="/engines/overview" element={<MachinePanel models={models} />} />
        <Route path="/engines/tts" element={<div>TTS 页已到</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.mocked(systemApi.recheck).mockReset();
});

describe('总览页 · 本机运行条件', () => {
  it('展示显卡/内存/磁盘与视觉档位摘要', async () => {
    renderPanel();
    expect(await screen.findByText(/RTX 4060 · 8GB · CUDA 12\.8/)).toBeTruthy();
    expect(screen.getByText('16 / 32 GB 可用')).toBeTruthy();
    expect(screen.getByText('200 GB')).toBeTruthy();
    expect(screen.getByText('NVIDIA RTX 4060 · 8GB · 本地视觉可用')).toBeTruthy();
    expect(screen.getByText('视觉可用档位：视觉 2B、视觉 4B')).toBeTruthy();
  });

  it('AMD 主机如实展示 Vulkan 视觉档位', async () => {
    renderPanel(AMD_HEALTH);
    expect(await screen.findByText('Radeon RX 6600 · 驱动 31.0.21006.1')).toBeTruthy();
    expect(screen.getByText('视觉可用档位：视觉 2B')).toBeTruthy();
  });

  it('无独立显卡：本地语音与视觉走 CPU 档', async () => {
    renderPanel(NONE_HEALTH);
    expect(await screen.findByText('未检测到独立显卡 · 走 CPU')).toBeTruthy();
    expect(screen.getByText('未检测到独立显卡 · CPU 运行')).toBeTruthy();
  });

  it('点「重新检测」→ 重新拉取本机健康', async () => {
    renderPanel();
    await screen.findByText('RTX 4060 · 8GB · CUDA 12.8');
    await waitFor(() => {
      const button = screen.getByText('重新检测').closest('button');
      expect(button?.classList.contains('ant-btn-loading')).toBe(false);
    });
    const recheckButton = screen.getByText('重新检测').closest('button');
    if (recheckButton === null) throw new Error('重新检测按钮不存在');
    fireEvent.click(recheckButton);
    await waitFor(() => {
      expect(systemApi.recheck).toHaveBeenCalledTimes(2);
    });
  });

  it('判定尾句：硬编由导出时真试编决定，三厂商都点名', async () => {
    renderPanel(AMD_HEALTH, [MODEL_4GB]);
    expect(await screen.findByText(/视频导出会真试编选择硬件编码器（NVENC \/ AMF \/ QSV）/)).toBeTruthy();
  });
});

describe('总览页 · 本机信息取不到', () => {
  function renderWithFailingHealth(): void {
    vi.mocked(systemApi.recheck).mockRejectedValue(new Error('sidecar 无响应'));
    render(
      <MemoryRouter initialEntries={['/engines/overview']}>
        <Routes>
          <Route path="/engines/overview" element={<MachinePanel models={[]} />} />
          <Route path="/engines/tts" element={<div>TTS 页已到</div>} />
        </Routes>
      </MemoryRouter>,
    );
  }

  it('recheck 取不到：三格显 —，原因常驻可见文本并给重试', async () => {
    renderWithFailingHealth();
    expect(await screen.findByText(/本机信息取不到：sidecar 无响应/)).toBeTruthy();
    expect(screen.getAllByText('—')).toHaveLength(3);
    expect(screen.queryByText(/待检测…/)).toBeNull();
  });

  it('重试取回了：故障行消失、三格回到真数', async () => {
    renderWithFailingHealth();
    await screen.findByText(/本机信息取不到：/);
    vi.mocked(systemApi.recheck).mockResolvedValue({ health: NVIDIA_HEALTH });
    fireEvent.click(screen.getByRole('button', { name: /^重\s?试$/ }));
    expect(await screen.findByText(/16 \/ 32 GB 可用/)).toBeTruthy();
    expect(screen.queryByText(/本机信息取不到：/)).toBeNull();
  });

  it('health 取到但缺字段：显 — · 服务端未给出', async () => {
    renderPanel({ ...NVIDIA_HEALTH, ram_total_gb: undefined, disk_free_gb: undefined });
    expect((await screen.findAllByText('— · 服务端未给出')).length).toBe(2);
  });
});