/** ASR / TTS / 视觉轨的「运行设备」选项：可用性读后端算好的 caps，不读厂商、不解析文案。
 *
 * GPU 是承诺，所以界面只提供会被接受的值。词汇是 auto/gpu/cpu：cuda/xpu/dml 都是
 * 厂商后端，用户词汇不区分，`actual` 回执里记厂商真值。两类缺席必须保留 GPU 而不是
 * 藏掉：显卡还在探测中、该引擎没有能力判据（audio.cpp / 云端）——「不知道」渲染成
 * 「不可用」就是假阴性（`unknown ≠ ok`）。
 */
import type { GpuInfo } from '@dramaclip/protocol';
import type { MachineSpecs } from './machineFit';

export interface DeviceOption {
  readonly label: string;
  readonly value: string;
  readonly disabled?: boolean;
}

const GPU_LABEL = 'GPU 加速（自动选最优线路）';

/** 视觉模型档位 → cap 名：`qwen3-vl-4b` → `local_visual_4b`、`gemma-4-e4b` → `local_visual_e4b`（后端 device_profile 同一批键）。 */
export function visualCapKey(modelId: string): string {
  return `local_visual_${modelId.slice(modelId.lastIndexOf('-') + 1)}`;
}

export function deviceOptions(args: {
  readonly engine: string;
  readonly saved: string;
  readonly gpu?: GpuInfo;
  readonly caps?: readonly string[];
  /** 判据不随引擎名走的域直接点名 cap 键（视觉轨按模型档位各有一条）。 */
  readonly capKey?: string;
}): readonly DeviceOption[] {
  const base: readonly DeviceOption[] = [
    { label: '自动（检测 GPU）', value: 'auto' },
    { label: 'CPU', value: 'cpu' },
  ];
  // 存量设置值 cuda 视同 gpu（后端归一同款口径），陈旧不可用提示才对得上
  const saved = args.saved === 'cuda' ? 'gpu' : args.saved;
  if (!args.gpu?.ready || args.capKey === undefined) {
    return [...base, { label: GPU_LABEL, value: 'gpu' }];
  }
  if (args.caps === undefined || args.caps.includes(args.capKey)) {
    return [...base, { label: GPU_LABEL, value: 'gpu' }];
  }
  if (saved !== 'gpu') return base;
  // 陈旧设置可见、可改走，而不是静默吞掉或渲染成空白
  return [
    ...base,
    { label: 'GPU（本机当前不可用）', value: 'gpu', disabled: true },
  ];
}

/** antd 形状：各域 tab 共用，选项生成只住在 `deviceOptions` 这一处。 */
export function deviceSelectProps(args: {
  readonly engine: string;
  readonly saved: string;
  readonly machine: MachineSpecs;
  readonly capKey?: string;
}): { readonly options: readonly DeviceOption[] } {
  return {
    options: deviceOptions({
      engine: args.engine,
      saved: args.saved,
      gpu: args.machine.gpu,
      caps: args.machine.caps,
      capKey: args.capKey,
    }),
  };
}