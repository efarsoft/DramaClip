import { describe, expect, it } from 'vitest';
import {
  DEFAULT_RAW_CLIP_OPTIONS,
  normalizeRawClipOptions,
  rawClipOptionsFromPlan,
  rawClipOptionsToWire,
} from '../rawClipOptions';

describe('rawClipOptions', () => {
  it('缺省和脏数据都回退到安全默认值', () => {
    expect(normalizeRawClipOptions(undefined)).toEqual(DEFAULT_RAW_CLIP_OPTIONS);
    expect(normalizeRawClipOptions({ source_mode: 'weird', target_duration_s: 1 })).toEqual(
      DEFAULT_RAW_CLIP_OPTIONS,
    );
  });

  it('兼容服务端 snake_case 与页面 camelCase 恢复', () => {
    expect(
      normalizeRawClipOptions({
        target_duration_s: 90,
        source_mode: 'single',
        avoid_history: false,
      }),
    ).toEqual({ targetDurationS: 90, sourceMode: 'single', avoidHistory: false });
    expect(
      normalizeRawClipOptions({
        targetDurationS: 45,
        sourceMode: 'cross',
        avoidHistory: true,
      }),
    ).toEqual({ targetDurationS: 45, sourceMode: 'cross', avoidHistory: true });
  });

  it('转成请求协议并能从落库 strategy 读回', () => {
    const options = { targetDurationS: 60, sourceMode: 'cross' as const, avoidHistory: true };
    expect(rawClipOptionsToWire(options)).toEqual({
      target_duration_s: 60,
      source_mode: 'cross',
      avoid_history: true,
    });
    expect(
      rawClipOptionsFromPlan({
        mode: 'raw_clip',
        timeline: [],
        narration_texts: [],
        strategy: { raw: rawClipOptionsToWire(options) },
      }),
    ).toEqual(options);
  });
});
