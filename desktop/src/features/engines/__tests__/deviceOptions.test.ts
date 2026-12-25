/** 设备选项：GPU 是承诺，界面只给会被后端接受的值（词汇 auto/gpu/cpu）。 */
import { describe, expect, it } from 'vitest';
import type { GpuInfo } from '@dramaclip/protocol';
import { deviceOptions, visualCapKey } from '../deviceOptions';

const NVIDIA_READY: GpuInfo = {
  ready: true, vendor: 'nvidia', name: 'RTX 4060', driver_version: '572.10',
  max_cuda_version: '12.8', memory_total_mb: 8188, compute_cap: '8.9',
};
const AMD_READY: GpuInfo = {
  ready: true, vendor: 'amd', name: 'Radeon RX 6600', driver_version: '31.0.21006.1',
  max_cuda_version: '', memory_total_mb: 8192, compute_cap: '',
};

describe('deviceOptions', () => {
  it('视觉档位 cap 名按模型 id 末段生成，Qwen 与 Gemma 同一口径', () => {
    expect(visualCapKey('qwen3-vl-4b')).toBe('local_visual_4b');
    expect(visualCapKey('gemma-4-e4b')).toBe('local_visual_e4b');
    expect(visualCapKey('gemma-4-e2b')).toBe('local_visual_e2b');
  });

  it('视觉档位在 caps 里 → 给可用 GPU', () => {
    const options = deviceOptions({
      engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-2b'), saved: 'auto',
      gpu: NVIDIA_READY, caps: ['local_visual_2b'],
    });
    expect(options.map((o) => o.value)).toEqual(['auto', 'cpu', 'gpu']);
    expect(options.find((o) => o.value === 'gpu')?.disabled).toBeFalsy();
  });

  it('视觉档位不在 caps → 不提供 GPU（AMD 与 N 卡同一口径，只读后端 caps）', () => {
    for (const gpu of [AMD_READY, NVIDIA_READY]) {
      const options = deviceOptions({
        engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-8b'), saved: 'auto',
        gpu, caps: ['local_visual_2b'],
      });
      expect(options.map((o) => o.value)).toEqual(['auto', 'cpu']);
    }
  });

  it('已保存 gpu 但模型档位不可用 → 该项仍在，disabled 且带说明', () => {
    const options = deviceOptions({
      engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-8b'), saved: 'gpu',
      gpu: AMD_READY, caps: [],
    });
    const gpu = options.find((o) => o.value === 'gpu');
    expect(gpu?.disabled).toBe(true);
    expect(gpu?.label).toBe('GPU（本机当前不可用）');
  });

  it('存量设置值 cuda 视同 gpu：陈旧提示同样可见', () => {
    const options = deviceOptions({
      engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-8b'), saved: 'cuda',
      gpu: AMD_READY, caps: [],
    });
    expect(options.find((o) => o.value === 'gpu')?.disabled).toBe(true);
  });

  it('显卡待探测 → 保留 GPU：探测中不等于不可用', () => {
    const options = deviceOptions({
      engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-2b'), saved: 'auto',
      gpu: { ...NVIDIA_READY, ready: false },
      caps: [],
    });
    expect(options.some((o) => o.value === 'gpu')).toBe(true);
  });

  it('caps 缺失 → 保留 GPU，不做假阴性', () => {
    const options = deviceOptions({
      engine: 'qwen3_vl', capKey: visualCapKey('qwen3-vl-2b'), saved: 'auto', gpu: NVIDIA_READY,
    });
    expect(options.some((o) => o.value === 'gpu')).toBe(true);
  });

  it('没有档位判据的引擎（audio.cpp / 云端）→ 不替它宣布可用性，原样给三档', () => {
    const options = deviceOptions({
      engine: 'audiocpp', saved: 'auto', gpu: AMD_READY, caps: [],
    });
    expect(options.map((o) => o.value)).toEqual(['auto', 'cpu', 'gpu']);
  });
});