/** GPU 卡文案按宿主厂商分支：AMD/Intel 主机不该再被告知「未检测到 NVIDIA 显卡」。
 *
 * 本地语音/视觉改为 audio.cpp + llama.cpp 按显卡自动选后端后，GPU 卡只陈述
 * 显卡事实与后端选择，不再依赖旧的 CUDA 运行库安装状态 RPC。
 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { GpuInfo } from '@dramaclip/protocol';
import { GpuCard } from '../GpuCard';

function card(vendor: GpuInfo['vendor'], name: string, device = 'auto'): void {
  render(
    <GpuCard
      info={{
        ready: true, vendor, name, driver_version: '31.0.1',
        max_cuda_version: '', memory_total_mb: 8192, compute_cap: '',
      }}
      device={device}
      onRefresh={() => undefined}
    />,
  );
}

describe('GpuCard 厂商分支', () => {
  afterEach(cleanup);

  it('amd → 说清 audio.cpp 走 Vulkan，视频导出可用 AMF', () => {
    card('amd', 'Radeon RX 6600');
    expect(screen.getByText(/升级 audio\.cpp \/ llama\.cpp 到 Vulkan 加速档/)).toBeTruthy();
    expect(
      screen.getByText(/Radeon RX 6600 · 驱动 31\.0\.1 · 视频导出可用 AMD 硬件编码（AMF，导出时真试编）/),
    ).toBeTruthy();
  });

  it('intel → 文案给 QSV', () => {
    card('intel', 'UHD Graphics 630');
    expect(screen.getByText(/视频导出可用 Intel 硬件编码（QSV，导出时真试编）/)).toBeTruthy();
  });

  it('other → 不点名厂商，只说真试编', () => {
    card('other', 'Microsoft Basic Display Adapter');
    expect(screen.getByText(/视频导出将真试编可用的硬件编码器/)).toBeTruthy();
  });

  it('none → 没有卡：本地语音与视觉走 CPU 档', () => {
    card('none', '');
    expect(screen.getByText(/未检测到独立显卡 · 本地语音与视觉走 CPU 档/)).toBeTruthy();
    expect(screen.getByText(/视频导出将真试编，全不可用回退 libx264/)).toBeTruthy();
  });

  it('nvidia → 提示升级 audio.cpp / llama.cpp 到 CUDA', () => {
    card('nvidia', 'RTX 4060');
    expect(screen.getByText(/升级 audio\.cpp \/ llama\.cpp 到 CUDA 加速档/)).toBeTruthy();
    expect(screen.getByText(/RTX 4060/)).toBeTruthy();
  });

  it('设备钉在 CPU：说明可切回自动启用 GPU', () => {
    card('nvidia', 'RTX 4060', 'cpu');
    expect(screen.getByText(/当前设置强制 CPU；如需 GPU 加速，切回「自动」并在下方升级运行时/)).toBeTruthy();
  });
});