/** 纯原片生成参数（前端表单态）与服务端 snake_case 协议转换。 */
import type { PlanData, PlanRawClipOptions } from '@dramaclip/protocol';

export type RawSourceMode = 'auto' | 'cross' | 'single';

export interface RawClipGeneration {
  /** 软目标秒数；null 表示不设时长预算。 */
  targetDurationS: number | null;
  sourceMode: RawSourceMode;
  avoidHistory: boolean;
}

export const DEFAULT_RAW_CLIP_OPTIONS: RawClipGeneration = {
  targetDurationS: null,
  sourceMode: 'auto',
  avoidHistory: true,
};

export const RAW_DURATION_PRESETS: readonly { value: number; label: string }[] = [
  { value: 30, label: '约 30 秒' },
  { value: 60, label: '约 1 分钟' },
  { value: 90, label: '约 1 分 30 秒' },
  { value: 180, label: '约 3 分钟' },
];

export function normalizeRawClipOptions(stored: unknown): RawClipGeneration {
  if (!stored || typeof stored !== 'object') return { ...DEFAULT_RAW_CLIP_OPTIONS };
  const record = stored as Record<string, unknown>;
  const target = 'target_duration_s' in record ? record.target_duration_s : record.targetDurationS;
  const source = 'source_mode' in record ? record.source_mode : record.sourceMode;
  const avoid = 'avoid_history' in record ? record.avoid_history : record.avoidHistory;
  return {
    targetDurationS:
      typeof target === 'number' && Number.isFinite(target) && target >= 5
        ? Math.round(target)
        : null,
    sourceMode: source === 'cross' || source === 'single' ? source : 'auto',
    avoidHistory: typeof avoid === 'boolean' ? avoid : true,
  };
}

export function rawClipOptionsToWire(
  options: RawClipGeneration,
): Required<PlanRawClipOptions> {
  return {
    target_duration_s: options.targetDurationS,
    source_mode: options.sourceMode,
    avoid_history: options.avoidHistory,
  };
}

export function rawClipOptionsFromPlan(planData: PlanData): RawClipGeneration {
  return normalizeRawClipOptions(planData.strategy?.raw);
}
