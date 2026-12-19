/**
 * 二级导航状态点：未配置 LLM 给硬缺口红色，待自检的转写/配音给警告色，
 * 可选域（VL/BGM）恒灰；全绿时总览与各域转绿。不新造就绪口径，结论来自 workReadiness。
 */
import { describe, expect, it } from 'vitest';
import { engineNavDots } from '../navStatus';
import { model, report, reportsOf, selftestOk, selftestsOf } from './fixtures';

describe('engineNavDots', () => {
  it('全新空态：LLM 红、转写配音黄、总览黄，运行时与可选域灰', () => {
    const dots = engineNavDots({
      models: [],
      reports: new Map(),
      settings: {},
      ffmpegVersion: '',
      llmConfigActive: false,
    });
    expect(dots).toMatchObject({
      overview: 'warn',
      llm: 'bad',
      asr: 'warn',
      tts: 'warn',
      runtime: 'idle',
      vision: 'idle',
      music: 'idle',
    });
  });

  it('FFmpeg 与 LLM 端点就位：运行时与文案转绿，但转写配音未就绪时总览仍黄', () => {
    const dots = engineNavDots({
      models: [],
      reports: new Map(),
      settings: {},
      ffmpegVersion: '7.1',
      llmConfigActive: true,
    });
    expect(dots.runtime).toBe('ok');
    expect(dots.llm).toBe('ok');
    expect(dots.asr).toBe('warn');
    expect(dots.overview).toBe('warn');
  });

  it('四环节全部就绪：总览与 ASR/TTS 转绿，可选域保持灰', () => {
    const mossId = 'audiocpp-moss-asr';
    const asr = model({
      model_id: mossId,
      kind: 'asr',
      engine: 'audiocpp',
      name: 'MOSS 识别',
    });
    const dots = engineNavDots({
      models: [asr],
      reports: reportsOf(report({ model_id: mossId, kind: 'asr', engine: 'audiocpp' })),
      selftests: selftestsOf([mossId, selftestOk()]),
      settings: {
        'asr.engine': 'audiocpp',
        'tts.engine': 'edge',
        'llm.base_url': 'https://x/v1',
      },
      ffmpegVersion: '8.1.1',
    });
    expect(dots).toMatchObject({
      overview: 'ok',
      runtime: 'ok',
      llm: 'ok',
      asr: 'ok',
      tts: 'ok',
      vision: 'idle',
      music: 'idle',
    });
  });
});
