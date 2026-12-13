// @vitest-environment node
/**
 * 设置页分区 spec（09-10 §4.6 / 卷二 #9）：两分区补入 + 键与消费端同源验收。
 * KNOWN_KEYS 是 service config.DEFAULTS 的镜像——服务端加键不会红，
 * 界面摆出服务端不认识的键才会红（假控件的第一道闸）。
 */
import { describe, expect, it } from 'vitest';
import { buildSections, type DynamicOptions } from '../sections';

/** service/dramaclip/infra/config.py DEFAULTS 的现有键（镜像，随服务端演进对账）。 */
const KNOWN_KEYS = new Set([
  'analysis.prescreen_threshold',
  'analysis.full_threshold',
  'narration.variants_per_mode',
  'narration.style_id',
  'narration.style_seed',
  'narration.angle_shift',
  'narration.presynth_auto',
  'subtitle.default_preset',
  'subtitle.smart_match',
  'subtitle.burn',
  'export.loudness_target_lufs',
  'export.loudness_true_peak_dbtp',
  'export.encoder',
  'export.width',
  'export.height',
  'export.ai_label',
  'export.aigc_metadata',
  'export.aigc_producer_code',
  'export.drama_name_layer',
  'agent_gateway.enabled',
  'agent_gateway.port',
  'agent_gateway.token',
  'export.dedup_jitter',
  'audio.voice_chain',
  'audio.bgm_mode',
  'audio.sfx.enabled',
  'download.hf_mirror',
  'download.ms_base',
  'hardware.max_parallel_jobs',
  'hardware.tts_parallel',
]);

const dynamic: DynamicOptions = {
  styles: [{ label: '通用', value: 'general' }],
  presets: [{ label: '冲突冲击', value: 'conflict-impact' }],
  // 目录取不到时才填原话；空串＝取到了，故障行不出现
  problems: { styles: '', presets: '' },
  retry: () => undefined,
};

function section(id: string) {
  for (const candidate of buildSections(dynamic)) {
    if (candidate.id === id) return candidate;
  }
  throw new Error(`分区不存在：${id}`);
}

describe('两分区补入', () => {
  it('「生产线默认值」有 K 默认 / 风格默认 / 时长档（从出片区搬来）', () => {
    // info 知情行无键，不进键序断言（插在生产默认值分区开头）
    const keys = section('production').fields.flatMap((f) => (f.key === undefined ? [] : [f.key]));
    expect(keys).toEqual([
      'narration.variants_per_mode',
      'narration.style_id',
      'narration.style_seed',
      'narration.angle_shift',
      'narration.presynth_auto',
    ]);
    expect(section('production').title).toBe('生产线默认值');
  });

  it('「字幕」分区接回 default_preset（有真消费端：export 渲染烧录）', () => {
    const fields = section('subtitle').fields;
    expect(fields.map((field) => field.key)).toEqual([
      'subtitle.default_preset',
      'subtitle.burn',
    ]);
    expect(fields[0]?.options?.({})).toEqual(dynamic.presets);
  });

  it('「字幕」分区的烧录开关（有真消费端：export 渲染只门 generated burner）', () => {
    const field = section('subtitle').fields.find((candidate) => candidate.key === 'subtitle.burn');
    expect(field?.type).toBe('switch');
    expect(field?.label).toBe('烧录生成字幕');
  });

  it('subtitle.smart_match 无消费端：不摆假控件', () => {
    const allKeys = buildSections(dynamic).flatMap((s) => s.fields.map((f) => f.key));
    expect(allKeys).not.toContain('subtitle.smart_match');
  });

  it('风格默认选项：「自动匹配」置顶，目录来自注入（与出片中心同键同源）', () => {
    const styleField = section('production').fields.find((f) => f.key === 'narration.style_id');
    expect(styleField?.options?.({})).toEqual([
      { label: '自动匹配（推荐）', value: 'auto' },
      { label: '通用', value: 'general' },
    ]);
  });
});

describe('AI 生成标注开关（业主裁决 2026-10-15：用户可决、默认关闭）', () => {
  it('「出片」分区含 export.ai_label 开关（有真消费端：export 渲染烧录）', () => {
    const field = section('export').fields.find((f) => f.key === 'export.ai_label');
    expect(field?.type).toBe('switch');
    expect(field?.label).toBe('AI 生成标注');
  });
});

describe('自动预合成配音开关（业主裁决 2026-12-10：默认关、用户可开）', () => {
  it('「生产线默认值」含 narration.presynth_auto 开关（有真消费端：plan_runner 入队门）', () => {
    const field = section('production').fields.find((f) => f.key === 'narration.presynth_auto');
    expect(field?.type).toBe('switch');
    expect(field?.label).toBe('规划后自动预合成配音');
  });

  it('帮助文案说清「默认关」与「关掉不影响出片」，不承诺一定更快', () => {
    const field = section('production').fields.find((f) => f.key === 'narration.presynth_auto');
    expect(field?.help).toContain('默认关闭');
    expect(field?.help).toContain('出片');
    expect(field?.help).not.toContain('更快');
  });
});

describe('旁白人声统一处理开关（0.2.8 E3：默认开、用户可关）', () => {
  it('「出片」分区含 audio.voice_chain 开关（有真消费端：export 渲染的段级混音）', () => {
    const field = section('export').fields.find((f) => f.key === 'audio.voice_chain');
    expect(field?.type).toBe('switch');
    expect(field?.label).toBe('旁白人声统一处理');
  });

  it('帮助文案说清只动旁白、不动原声', () => {
    const field = section('export').fields.find((f) => f.key === 'audio.voice_chain');
    expect(field?.help).toContain('旁白');
    expect(field?.help).toContain('原片原声');
  });
});

describe('BGM 铺法（0.2.8 E1：默认按情绪分段，单曲留作回退）', () => {
  it('「出片」分区含 audio.bgm_mode 选择器（有真消费端：出片选床）', () => {
    const field = section('export').fields.find((f) => f.key === 'audio.bgm_mode');
    expect(field?.type).toBe('select');
    expect(field?.options?.({})).toEqual([
      { label: '按情绪分段（推荐）', value: 'cue' },
      { label: '整片一床', value: 'single' },
    ]);
  });
});

describe('转场音效（0.2.8 E2：默认关，只一个开关没有音量）', () => {
  it('「出片」分区含 audio.sfx.enabled 开关（有真消费端：export 渲染的音效铺底）', () => {
    const field = section('export').fields.find((f) => f.key === 'audio.sfx.enabled');
    expect(field?.type).toBe('switch');
    expect(field?.label).toBe('转场音效');
  });

  it('帮助文案写清三个位置与默认关，且不含音量滑杆的字眼', () => {
    const field = section('export').fields.find((f) => f.key === 'audio.sfx.enabled');
    expect(field?.help).toContain('三个位置');
    expect(field?.help).toContain('默认关闭');
    expect(field?.help).not.toContain('音量调节');
  });
});

describe('键与消费端同源验收', () => {
  it('界面上每个控件的键都是服务端认识的键', () => {
    const allKeys = buildSections(dynamic).flatMap((s) =>
      s.fields.flatMap((f) => (f.key === undefined ? [] : [f.key])),
    );
    for (const key of allKeys) {
      expect(KNOWN_KEYS.has(key), key).toBe(true);
    }
  });

  it('分区顺序：出片 → 生产线默认值 → 分析 → 字幕 → Agent 网关 → 下载 → 硬件', () => {
    expect(buildSections(dynamic).map((s) => s.id)).toEqual([
      'export',
      'production',
      'analysis',
      'subtitle',
      'agent-gateway',
      'download',
      'hardware',
    ]);
  });
});

describe('视频编码选项（规格 §4.4：值必须是 ffmpeg 真编码器名，帮助文案承诺同一套）', () => {
  it('五个选项：自动 → NVENC → AMF → QSV → libx264', () => {
    const field = section('export').fields.find((f) => f.key === 'export.encoder');
    expect(field?.options?.({})).toEqual([
      { label: '自动（推荐）', value: 'auto' },
      { label: 'NVIDIA GPU（NVENC）', value: 'h264_nvenc' },
      { label: 'AMD GPU（AMF）', value: 'h264_amf' },
      { label: 'Intel 核显（QSV）', value: 'h264_qsv' },
      { label: '纯 CPU（libx264）', value: 'libx264' },
    ]);
  });

  it('帮助文案承诺 AMF / QSV，且不出现 DirectML（业主裁决：不做非 CUDA 的 AI 加速）', () => {
    const field = section('export').fields.find((f) => f.key === 'export.encoder');
    expect(field?.help).toContain('AMF');
    expect(field?.help).toContain('QSV');
    expect(field?.help).not.toContain('DirectML');
  });
});

describe('配音并行数（2026-12-09 内存超卖事故后补的入口）', () => {
  it('默认项是串行，自动排在它后面（保留但默认不启用）', () => {
    const field = section('hardware').fields.find((f) => f.key === 'hardware.tts_parallel');
    const options = field?.options?.({}) ?? [];
    expect(options[0]).toEqual({ label: '串行（推荐）', value: '1' });
    expect(options.map((o) => o.value)).toContain('0');
  });

  it('帮助文案把「自动会先扣系统预留」说清楚，不承诺并行一定更快', () => {
    const field = section('hardware').fields.find((f) => f.key === 'hardware.tts_parallel');
    expect(field?.help).toContain('预留');
    expect(field?.help).not.toContain('更快');
  });
});
