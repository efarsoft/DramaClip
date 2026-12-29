/**
 * 引擎短名 ↔ 展示名/音色表的对账。
 *
 * 撤下的引擎（sherpa-onnx melo，2026-09-20）必须从下拉与音色表里一起消失：留在表里，
 * 业主就能选中一个工厂造不出来的引擎，直到导出才听见失败。
 * 同时它得被「原样回显」而不是报错——设置值可能比代码旧，UI 上不认识也要照实说出来。
 */
import { describe, expect, it } from 'vitest';
import {
  TTS_ENGINES,
  isAudiocppPresetVoice,
  isModelFreeEngine,
  ttsEngineLabel,
  voiceOptions,
  voiceSettingKey,
  voiceSlotKey,
} from '../ttsVoices';

describe('配音引擎下拉与音色表', () => {
  it('下拉里只有工厂真能创建的引擎：audio.cpp 本地 + 三云端在册', () => {
    expect([...TTS_ENGINES]).toEqual([
      'audiocpp',
      'edge',
      'cosyvoice_cloud',
      'openai_compat',
    ]);
  });

  it('audio.cpp 预置音色使用其 Kokoro 音色 ID，旧 zf_001 编号不混入', () => {
    const options = voiceOptions('audiocpp');
    const values = new Set<string>();
    for (const group of options) {
      const children = (group as { options?: { value?: string }[] }).options ?? [group];
      for (const item of children) {
        if (typeof item.value === 'string') values.add(item.value);
      }
    }
    expect(values.has('zf_xiaobei')).toBe(true);
    expect(values.has('zm_yunxi')).toBe(true);
    expect(values.has('zf_001')).toBe(false);
    expect(isAudiocppPresetVoice('zf_xiaobei')).toBe(true);
    expect(isAudiocppPresetVoice('C:/voice/ref.wav')).toBe(false);
    expect(ttsEngineLabel('audiocpp')).toBe('本地配音');
  });

  it('撤下的旧本地 TTS 引擎没有音色可给，标签原样回显', () => {
    expect(voiceOptions('indextts2')).toEqual([]);
    expect(voiceOptions('kokoro')).toEqual([]);
    expect(ttsEngineLabel('indextts2')).toBe('indextts2');
    expect(ttsEngineLabel('kokoro')).toBe('kokoro');
  });

  it('撤下的引擎既没有音色可给，也没有编出来的名字', () => {
    expect(voiceOptions('sherpa_melo')).toEqual([]);
    expect(ttsEngineLabel('sherpa_melo')).toBe('sherpa_melo');
  });

  it('对照：在册引擎两样都有（否则上一条是空转通过的）', () => {
    expect(voiceOptions('audiocpp').length).toBeGreaterThan(0);
    expect(ttsEngineLabel('audiocpp')).toBe('本地配音');
  });

  it('只有云端引擎免装模型：本地引擎一律有「缺模型」这一态', () => {
    expect(isModelFreeEngine('edge')).toBe(true);
    expect(isModelFreeEngine('audiocpp')).toBe(false);
  });

  it('cosyvoice 云端音色表对齐官方列表：性别分组修正、下架音色移除', () => {    const options = voiceOptions('cosyvoice_cloud');
    expect(options.length).toBeGreaterThan(0);
    const labelOf = new Map(options.map((o) => [o.value as string, o.label as string]));
    // 官方音色列表核对（help.aliyun.com/zh/model-studio/cosyvoice-voice-list）：
    // longhua_v2 / longqiang_v2 是女声、longshu_v2 是男声——错组会把业主引向错误音色
    expect(labelOf.get('longhua_v2')).toContain('女声');
    expect(labelOf.get('longqiang_v2')).toContain('女声');
    expect(labelOf.get('longshu_v2')).toContain('男声');
    expect(labelOf.get('longlaotie_v2')).toContain('男声');
    // longxiang_v2 已不在官方列表——留在表里就是一条合不成的路
    expect(labelOf.has('longxiang_v2')).toBe(false);
  });

  it('Qwen TTS 音色按 3.0/3.1 模型代际隔离', () => {
    const v31 = voiceOptions('cosyvoice_cloud', 'qwen-audio-3.1-tts-flash');
    const v31Values = v31.map((item) => item.value);
    expect(v31Values).toContain('longanhuan_v3.1');
    expect(v31Values).not.toContain('longanhuan_v3.6');

    const v30 = voiceOptions('cosyvoice_cloud', 'qwen-audio-3.0-tts-flash');
    expect(v30.map((item) => item.value)).toContain('longanhuan_v3.6');
  });

  it('Qwen3-TTS 使用独立的首字母大写音色名，不混入 Qwen-Audio 长 ID', () => {
    const options = voiceOptions('cosyvoice_cloud', 'qwen3-tts-flash');
    expect(options.map((item) => item.value)).toContain('Cherry');
    expect(options.map((item) => item.value)).not.toContain('longanhuan_v3.1');
  });

  it('CosyVoice v3.5 不提供系统音色下拉，只允许填写复刻/设计 ID', () => {
    expect(voiceOptions('cosyvoice_cloud', 'cosyvoice-v3.5-flash')).toEqual([]);
    const v3 = voiceOptions('cosyvoice_cloud', 'cosyvoice-v3-flash');
    expect(v3.map((item) => item.value)).toContain('longanyang');
  });

  it('双角色音色键与后端读的键一致：错一个字两人就同色', () => {
    expect(voiceSlotKey('audiocpp', 'a')).toBe('tts.voice.audiocpp.a');
    expect(voiceSlotKey('audiocpp', 'b')).toBe('tts.voice.audiocpp.b');
    // 主参考音的键不能被 A/B 顶掉（升级前只配了 `tts.voice` 的旧库靠它回落）
    expect(voiceSettingKey('audiocpp')).toBe('tts.voice.audiocpp');
  });
});
