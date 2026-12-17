// 开工就绪度：四格绿/红一律由设置值 + 资产状态（校验+自检两层）+ 真实探测到的渲染版本折算，
// 前端不得写死任何「免装 / 已就绪」。
import { describe, expect, it } from 'vitest';
import { workReadiness } from '../workReadiness';
import { model, report, reportsOf, selftestOk, selftestsOf } from './fixtures';

const MOSS_ID = 'audiocpp-moss-asr';
const asr = model({
  model_id: MOSS_ID,
  kind: 'asr',
  engine: 'audiocpp',
  name: 'MOSS 识别',
  required: true,
});

const READY = reportsOf(report({ model_id: MOSS_ID, kind: 'asr', engine: 'audiocpp' }));
const TESTED = selftestsOf([MOSS_ID, selftestOk()]);

describe('workReadiness · 全绿', () => {
  it('四个环节全绿 → 可开工', () => {
    const steps = workReadiness({
      models: [asr],
      reports: READY,
      selftests: TESTED,
      settings: { 'asr.engine': 'audiocpp', 'tts.engine': 'edge', 'llm.base_url': 'https://x/v1' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps.map((s) => s.ok)).toEqual([true, true, true, true]);
    expect(steps[3]?.detail).toBe('ffmpeg 8.1.1');
  });

  it('校验过了但没自检 → 转写格红「待自检」', () => {
    const steps = workReadiness({
      models: [asr],
      reports: READY,
      settings: { 'asr.engine': 'audiocpp', 'tts.engine': 'edge', 'llm.base_url': 'https://x/v1' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps[0]?.ok).toBe(false);
    expect(steps[0]?.detail).toBe('MOSS 识别 · 待自检');
  });
});

describe('workReadiness · 转写环节', () => {
  it('ASR 选的模型没落盘 → 该环节红，且说清缺哪个', () => {
    const steps = workReadiness({
      models: [
        model({
          model_id: MOSS_ID,
          kind: 'asr',
          engine: 'audiocpp',
          name: 'MOSS 识别',
          status: 'not_installed',
          size_bytes: 0,
        }),
      ],
      reports: reportsOf(),
      settings: { 'asr.engine': 'audiocpp' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps[0]?.ok).toBe(false);
    expect(steps[0]?.detail).toContain('缺模型');
  });

  it('云端 ASR 引擎按 asr.engine 找回对应资产', () => {
    const cloud = model({
      model_id: 'dashscope-cloud-asr',
      kind: 'asr',
      engine: 'dashscope_cloud',
      name: '百炼云端识别',
    });
    const steps = workReadiness({
      models: [cloud],
      reports: reportsOf(report({ model_id: 'dashscope-cloud-asr', kind: 'asr', engine: 'dashscope_cloud' })),
      selftests: selftestsOf(['dashscope-cloud-asr', selftestOk({ chars: 42 })]),
      settings: { 'asr.engine': 'dashscope_cloud' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps[0]?.ok).toBe(true);
    expect(steps[0]?.detail).toBe('百炼云端识别 · 就绪');
  });
});

describe('workReadiness · 配音环节', () => {
  it('云端 Edge 免装即绿；本地 Kokoro 缺模型则红', () => {
    const edge = workReadiness({
      models: [],
      reports: reportsOf(),
      settings: { 'tts.engine': 'edge' },
      ffmpegVersion: '8.1.1',
    });
    expect(edge[2]?.ok).toBe(true);
    expect(edge[2]?.detail).toBe('Edge · 免装');
    const kokoro = workReadiness({
      models: [model({ status: 'not_installed', size_bytes: 0 })],
      reports: reportsOf(),
      settings: { 'tts.engine': 'audiocpp' },
      ffmpegVersion: '8.1.1',
    });
    expect(kokoro[2]?.ok).toBe(false);
    expect(kokoro[2]?.detail).toBe('Kokoro 82M 中文 · 缺模型');
  });

  it('未选引擎（设置值为空）不得算绿', () => {
    const steps = workReadiness({
      models: [],
      reports: reportsOf(),
      settings: { 'tts.engine': '' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps[2]?.ok).toBe(false);
    expect(steps[2]?.detail).toBe('未选引擎');
  });
});

describe('workReadiness · 文案与渲染环节', () => {
  it('LLM 未配置只红文案那一格，且指向 llm tab', () => {
    const steps = workReadiness({
      models: [asr],
      reports: READY,
      selftests: TESTED,
      settings: { 'asr.engine': 'audiocpp', 'tts.engine': 'edge' },
      ffmpegVersion: '8.1.1',
    });
    expect(steps.map((s) => s.ok)).toEqual([true, false, true, true]);
    expect(steps[1]?.tab).toBe('llm');
    expect(steps[1]?.detail).toBe('未配置 · 解说模式不可用');
  });

  it('渲染环节只看真探测到的版本，空串即红', () => {
    const steps = workReadiness({
      models: [asr],
      reports: READY,
      selftests: TESTED,
      settings: { 'asr.engine': 'audiocpp', 'llm.base_url': 'https://x/v1' },
      ffmpegVersion: '',
    });
    expect(steps[3]?.ok).toBe(false);
    expect(steps[3]?.detail).toContain('不可用');
  });
});