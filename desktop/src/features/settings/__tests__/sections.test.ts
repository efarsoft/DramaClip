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
  'analysis.full_threshold',
  'narration.variants_per_mode',
  'narration.drafts_per_variant',
  'narration.style_id',
  'narration.style_seed',
  'narration.angle_shift',
  'narration.evidence_mode',
  'narration.evidence_match_threshold',
  'narration.evidence_min_quotes',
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
  'export.bgm',
  'export.auto_resume',
  'export.tts_verify',
  'export.segment_parallel',
  'export.x264_preset',
  'vision.quality',
  'analysis.ocr_enabled',
  'analysis.ocr_device',
  'analysis.ocr_max_frames',
  'analysis.ocr_max_chars',
  'analysis.ocr_workers',
  'analysis.auto_naming',
  'analysis.auto_character_ai',
  'narration.retell_check',
  'narration.rewrite_loop',
  'narration.increment_level',
  'narration.script_audit',
  'desktop.notify_export_done',
  'desktop.notify_autopilot',
  'export.output_dir',
  'autopilot.enabled_global',
  'autopilot.batch_exports',
  'autopilot.max_exports_per_project',
  'autopilot.max_auto_replans',
  'autopilot.global_pause',
  'autopilot.default_plan_enabled',
  'autopilot.default_plan_modes',
  'autopilot.default_plan_k',
  'download.hf_mirror',
  'download.ms_base',
  'hardware.max_parallel_jobs',
  'hardware.analysis_parallel',
  'hardware.tts_parallel',
  'hardware.cloud_tts_parallel',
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

describe('文案与解说分区（V2：补复述/改写/审计三个真实开关）', () => {
  it('键序为 K/风格/种子/偏移/预合成 + 复述/改写/审计，标题为「文案与解说」', () => {
    // info 知情行无键，不进键序断言（插在分区开头）
    const keys = section('production').fields.flatMap((f) => (f.key === undefined ? [] : [f.key]));
    expect(keys).toEqual([
      'narration.variants_per_mode',
      'narration.drafts_per_variant',
      'narration.style_id',
      'narration.style_seed',
      'narration.angle_shift',
      'narration.evidence_mode',
      'narration.evidence_match_threshold',
      'narration.evidence_min_quotes',
      'narration.presynth_auto',
      'narration.retell_check',
      'narration.rewrite_loop',
      'narration.increment_level',
      'narration.script_audit',
    ]);
    expect(section('production').title).toBe('文案与解说');
  });

  it('多稿择优是 1~3 的数字项，文案说清默认 2 与成本倍数', () => {
    const field = section('production').fields.find(
      (f) => f.key === 'narration.drafts_per_variant',
    );
    expect(field?.type).toBe('number');
    expect(field?.min).toBe(1);
    expect(field?.max).toBe(3);
    expect(field?.help).toContain('默认 2');
    expect(field?.help).toContain('token');
  });

  it('三个质检开关默认开且有真实消费端（narration / script_driver）', () => {
    for (const key of [
      'narration.retell_check',
      'narration.rewrite_loop',
      'narration.script_audit',
    ]) {
      const field = section('production').fields.find((f) => f.key === key);
      expect(field?.type, key).toBe('switch');
    }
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

  it('分区顺序：出片 → 自动出片 → 生产线默认值 → 分析 → 字幕 → Agent 网关 → 下载 → 硬件', () => {
    expect(buildSections(dynamic).map((s) => s.id)).toEqual([
      'export',
      'autopilot',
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

  it('云端配音使用独立自动档，不与本地克隆内存闸混用', () => {
    const field = section('hardware').fields.find(
      (f) => f.key === 'hardware.cloud_tts_parallel',
    );
    const options = field?.options?.({}) ?? [];
    expect(options[0]).toEqual({ label: '自动（推荐）', value: '0' });
    expect(options.map((o) => o.value)).toEqual(['0', '1', '2', '3', '4']);
    expect(field?.help).toContain('Retry-After');
  });
});

describe('分析/OCR/导出三个并发档位（2026-12-25 开放）', () => {
  const parallelKeys = [
    'hardware.analysis_parallel',
    'analysis.ocr_workers',
    'export.segment_parallel',
  ];

  it('都在「性能与硬件」分区，是选择器且自动档值为 0、含 1~4', () => {
    for (const key of parallelKeys) {
      const field = section('hardware').fields.find((candidate) => candidate.key === key);
      expect(field?.type, key).toBe('select');
      const values = (field?.options?.({}) ?? []).map((option) => option.value);
      expect(values[0], key).toBe('0');
      expect(values.slice(1), key).toEqual(['1', '2', '3', '4']);
    }
  });

  it('分析并发文案澄清单剧内仍串行且重启生效，不暗示集间并行', () => {
    const help =
      section('hardware').fields.find((f) => f.key === 'hardware.analysis_parallel')?.help ?? '';
    expect(help).toContain('重启');
    expect(help).toContain('仍按顺序');
    expect(help).toContain('不是集间并行');
  });

  it('OCR 并发文案提示 DirectML 同队列与保守档位', () => {
    const help =
      section('hardware').fields.find((f) => f.key === 'analysis.ocr_workers')?.help ?? '';
    expect(help).toContain('DirectML');
    expect(help).toContain('1–2');
  });

  it('导出并发文案说明软编线程均分且不使段缓存失效', () => {
    const help =
      section('hardware').fields.find((f) => f.key === 'export.segment_parallel')?.help ?? '';
    expect(help).toContain('均分');
    expect(help).toContain('缓存');
  });
});

describe('分析后人物与 AI 命名自动化（2026-12-26）', () => {
  it('两个开关都在素材分析分区且为 switch（默认值由服务端 DEFAULTS 给）', () => {
    for (const key of ['analysis.auto_naming', 'analysis.auto_character_ai']) {
      const field = section('analysis').fields.find((candidate) => candidate.key === key);
      expect(field?.type, key).toBe('switch');
    }
  });

  it('文案说清自动采纳边界与 AI 失败回退，不暗示 AI 结果直接进配音', () => {
    const naming =
      section('analysis').fields.find((f) => f.key === 'analysis.auto_naming')?.help ?? '';
    expect(naming).toContain('高置信');
    expect(naming).toContain('待确认');
    const ai =
      section('analysis').fields.find((f) => f.key === 'analysis.auto_character_ai')?.help ?? '';
    expect(ai).toContain('回退');
  });
});

describe('设置 V2 结构（2026-12 设计稿）', () => {
  it('OCR 上限与自动续渲/回环校验收进高级折叠组', () => {
    const analysisAdv = section('analysis').fields.filter((f) => f.advanced);
    expect(analysisAdv.map((f) => f.key)).toEqual([
      'analysis.ocr_max_frames',
      'analysis.ocr_max_chars',
    ]);
    const exportAdv = section('export').fields.filter((f) => f.advanced);
    expect(exportAdv.map((f) => f.key)).toEqual([
      'export.auto_resume',
      'export.tts_verify',
    ]);
    expect(section('analysis').advancedTitle).toContain('OCR');
  });

  it('AIGC 编码行声明随隐式标识开关展开', () => {
    const code = section('export').fields.find((f) => f.key === 'export.aigc_producer_code');
    expect(code?.revealIfOn).toBe('export.aigc_metadata');
  });

  it('画布宽高是配对数字控件（第二键 export.height）', () => {
    const size = section('export').fields.find((f) => f.key === 'export.width');
    expect(size?.type).toBe('sizePair');
    expect(size?.pair?.key).toBe('export.height');
  });

  it('导出完成通知开关在出片区（渲染层消费，默认开由服务端 DEFAULTS 给）', () => {
    const field = section('export').fields.find((f) => f.key === 'desktop.notify_export_done');
    expect(field?.type).toBe('switch');
    expect(field?.label).toContain('通知');
  });

  it('每个分区都有副标题（设计稿 panel-sub）', () => {
    for (const s of buildSections(dynamic)) {
      expect(s.subtitle && s.subtitle.length > 0, s.id).toBe(true);
    }
  });
});

describe('无人值守自动出片总闸（导入即走）', () => {
  it('主开关默认语义为开启，预算字段随开关展开且范围对齐服务端硬顶', () => {
    const auto = section('autopilot');
    const enabled = auto.fields.find((f) => f.key === 'autopilot.enabled_global');
    const batch = auto.fields.find((f) => f.key === 'autopilot.batch_exports');
    const cap = auto.fields.find((f) => f.key === 'autopilot.max_exports_per_project');
    const replan = auto.fields.find((f) => f.key === 'autopilot.max_auto_replans');
    const pause = auto.fields.find((f) => f.key === 'autopilot.global_pause');
    const defaultPlan = auto.fields.find(
      (f) => f.key === 'autopilot.default_plan_enabled',
    );
    const defaultModes = auto.fields.find(
      (f) => f.key === 'autopilot.default_plan_modes',
    );
    const defaultK = auto.fields.find((f) => f.key === 'autopilot.default_plan_k');

    expect(enabled?.type).toBe('switch');
    expect(enabled?.help).toContain('默认开启');
    expect(batch?.type).toBe('number');
    expect(batch?.min).toBe(1);
    expect(batch?.max).toBe(20);
    expect(batch?.revealIfOn).toBe('autopilot.enabled_global');
    expect(cap?.type).toBe('number');
    expect(cap?.min).toBe(1);
    expect(cap?.max).toBe(500);
    expect(cap?.revealIfOn).toBe('autopilot.enabled_global');
    expect(replan?.type).toBe('number');
    expect(replan?.min).toBe(0);
    expect(replan?.max).toBe(3);
    expect(replan?.revealIfOn).toBe('autopilot.enabled_global');
    // 全局暂停是运行时 kill switch，对手动启动的链也生效，不随 enroll 总闸折叠。
    expect(pause?.type).toBe('switch');
    expect(pause?.revealIfOn).toBeUndefined();
    expect(pause?.help).toContain('已经在配音、渲染中的任务会跑完');
    expect(pause?.help).toContain('不改变单条链的暂停或待处理状态');
    // 新剧统一规划规模是 enroll 总闸下的可选项，关闭即恢复逐剧首次授权。
    expect(defaultPlan?.type).toBe('switch');
    expect(defaultPlan?.revealIfOn).toBe('autopilot.enabled_global');
    expect(defaultPlan?.help).toContain('默认开启');
    expect(defaultPlan?.help).toContain('授权弹窗');
    expect(defaultPlan?.help).toContain('关闭本开关即恢复逐剧确认');
    // 默认规模的模式多选与 K 仅在总闸和统一规模开关同时打开时出现。
    expect(defaultModes?.type).toBe('modeMultiSelect');
    expect(defaultModes?.revealIfOn).toEqual([
      'autopilot.enabled_global',
      'autopilot.default_plan_enabled',
    ]);
    expect(defaultK?.type).toBe('number');
    expect(defaultK?.min).toBe(1);
    expect(defaultK?.max).toBe(8);
    expect(defaultK?.revealIfOn).toEqual([
      'autopilot.enabled_global',
      'autopilot.default_plan_enabled',
    ]);
  });

  it('帮助文案说清停止条件与对已有链/已有项目的边界，不承诺自动补跑', () => {
    const help = section('autopilot').fields[0]?.help ?? '';
    expect(help).toContain('暂停');
    expect(help).toContain('已有项目不会补跑');
  });
});
