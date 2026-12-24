// @vitest-environment jsdom
/** 音色卡显示口径：徽章四档、来源行、能不能「设为旁白」——判据一处写、三处共用。 */
import { describe, expect, it } from 'vitest';
import type { VoiceProfileView } from '@dramaclip/protocol';
import {
  badgeOf,
  canonicalEngine,
  capabilityLabel,
  capabilityOf,
  descLine,
  effectiveVoiceLabel,
  engineLabel,
  fixedModelLabel,
  humanizeSourceNote,
  kindLabel,
  modelSourceLabel,
  setVoiceBlocked,
  sortCards,
  sourceLines,
  suitsEngine,
  voiceGroup,
  waveBars,
} from '../voiceLibrary';

function card(extra: Partial<VoiceProfileView> = {}): VoiceProfileView {
  return {
    id: 'vp_1',
    name: '林晚',
    engine: 'audiocpp',
    kind: 'reference',
    payload: 'voices/vp_1/seed.wav',
    fingerprint: 'a'.repeat(64),
    lang: 'zh',
    derived_from: null,
    source: 'auto',
    qc: { duration_s: 12.44, grade: 'good', usable: true, reason: '' },
    sample_path: '',
    volatile: false,
    created_at: 100,
    archived_at: null,
    usable: true,
    referenced_by: 0,
    is_builtin: false,
    origin_note: '',
    ...extra,
  };
}

describe('badgeOf · 四档状态', () => {
  it('能用且不依赖平台 → 可用', () => {
    expect(badgeOf(card())).toMatchObject({ label: '可用', tone: 'success' });
  });

  it('云端预设 → info 并说清代价，不写「可能过期」这种含糊话', () => {
    const badge = badgeOf(card({ kind: 'preset.cloud', volatile: true }));
    expect(badge.tone).toBe('info');
    expect(badge.why).toContain('变声');
  });

  it('质检 poor → 不可用（error），原因原样带着', () => {
    const badge = badgeOf(
      card({ usable: false, qc: { grade: 'poor', usable: false, reason: '时长 1.2s 低于 3s 下限' } }),
    );
    expect(badge).toMatchObject({ label: '不可用', tone: 'error' });
    expect(badge.why).toContain('低于 3s');
  });

  it('质检 fair → 需清洗（warning）', () => {
    const badge = badgeOf(
      card({ usable: false, qc: { grade: 'fair', usable: false, reason: '底噪偏大' } }),
    );
    expect(badge).toMatchObject({ label: '需清洗', tone: 'warning' });
  });

  it('归档优先于可用性：归档卡就算质检是 good 也报已归档', () => {
    expect(badgeOf(card({ archived_at: 200 })).label).toBe('已归档');
  });
});

describe('capabilityOf · 区分参考音色与模型固定音色', () => {
  it('reference 是可克隆参考音，本地/云端 preset 是固定音色', () => {
    expect(capabilityOf(card({ kind: 'reference' }))).toBe('clone');
    expect(capabilityLabel(card({ kind: 'reference' }))).toBe('参考音色（可克隆）');

    const kokoro = card({ kind: 'preset.local', engine: 'audiocpp' });
    expect(capabilityOf(kokoro)).toBe('fixed');
    expect(capabilityLabel(kokoro)).toBe('模型固定音色（Kokoro 82M，不支持克隆）');
    expect(fixedModelLabel(kokoro)).toBe('Kokoro 82M');
    expect(modelSourceLabel(kokoro)).toBe('Kokoro 82M（kokoro_tts）');

    const cloud = card({ kind: 'preset.cloud', engine: 'dashscope' });
    expect(capabilityOf(cloud)).toBe('cloud');
    expect(capabilityLabel(cloud)).toBe('云端音色');
    expect(fixedModelLabel(cloud)).toBe('');
    expect(modelSourceLabel(cloud)).toBe('百炼');
  });
});

describe('effectiveVoiceLabel · 跟随全局时把内部 ID 翻译成用户能认的声音', () => {
  it('能对上音色库的卡：显示卡名与能力，不暴露 zf_xiaobei', () => {
    const builtin = card({
      id: 'builtin-zf026',
      name: '温柔妈妈',
      source: 'builtin',
      kind: 'preset.local',
      engine: 'audiocpp',
      payload: 'zf_xiaobei',
    });
    expect(effectiveVoiceLabel('zf_xiaobei', [builtin])).toBe(
      '温柔妈妈 · 模型固定音色（Kokoro 82M，不支持克隆）',
    );
  });

  it('库里没有对应卡时也不赤裸显示 Kokoro 内部 ID，普通云端音色原样回显', () => {
    expect(effectiveVoiceLabel('zf_xiaobei', [])).toBe('Kokoro 82M 固定音色（zf_xiaobei）');
    expect(effectiveVoiceLabel('zh-CN-XiaoxiaoNeural', [])).toBe('zh-CN-XiaoxiaoNeural');
    expect(effectiveVoiceLabel('', [])).toBe('未设置（出片时会提示）');
  });
});

describe('descLine / sourceLines · 列表副标题与来源列', () => {
  it('优质克隆：副标题写明可克隆，来源列给来路与样本时长', () => {
    const profile = card();
    expect(descLine(profile)).toBe('干净参考音 · 可克隆');
    expect(sourceLines(profile)).toEqual({ primary: '本剧提取 · 可克隆', secondary: '样本 12.4s' });
  });

  it('拿不到时长时来源列退化为「参考音频」，不写 0.0s', () => {
    const profile = card({ qc: {} });
    expect(sourceLines(profile).secondary).toBe('参考音频');
  });

  it('质检没过的克隆：副标题提示待整理，具体原因留给徽章与详情', () => {
    const profile = card({
      usable: false,
      qc: { grade: 'fair', usable: false, reason: '底噪偏大' },
    });
    expect(descLine(profile)).toBe('参考音色待整理 · 可克隆');
  });

  it('模型固定音色：副标题和来源列都标注所属模型与不支持克隆', () => {
    const builtin = card({ source: 'builtin', kind: 'preset.local', engine: 'audiocpp' });
    expect(descLine(builtin)).toBe('Kokoro 82M 固定音色 · 不支持克隆');
    expect(sourceLines(builtin)).toEqual({
      primary: 'Kokoro 82M 模型固定 · 不参与克隆',
      secondary: '样本 12.4s',
    });
  });

  it('云端预设：副标题是云端音色，来源列写供应商与在线代价', () => {
    const cloud = card({
      source: 'cloud_seed',
      kind: 'preset.cloud',
      engine: 'edge',
      qc: {},
      volatile: true,
    });
    expect(descLine(cloud)).toBe('云端音色 · Edge');
    expect(sourceLines(cloud)).toEqual({
      primary: '云端固定音色 · Edge',
      secondary: '供应商可能调整或下架',
    });
  });

  it('波形条由 id 确定性生成：同 id 同形状、数量固定且高度在区间内', () => {
    const a = waveBars('vp_1');
    const b = waveBars('vp_1');
    expect(a).toEqual(b);
    expect(a).toHaveLength(16);
    expect(a.every((h) => h >= 8 && h <= 27)).toBe(true);
    expect(waveBars('vp_2')).not.toEqual(a);
  });

  it('云端预设的形态自己就带着代价：固定音色·云端', () => {
    expect(kindLabel('preset.cloud')).toBe('固定音色·云端');
  });

  it('没登记过的引擎照原名显示，不猜也不留空', () => {
    expect(engineLabel('some_new_engine')).toBe('some_new_engine');
  });
});

describe('setVoiceBlocked · 不给点的原因', () => {
  const ctx = { engine: 'audiocpp', projectId: 'p1' };

  it('卡可用、项目已打开、引擎对得上 → 可点', () => {
    expect(setVoiceBlocked(card(), ctx)).toBe('');
  });

  it('没打开项目 → 说「先打开一部剧」，不是「卡有问题」', () => {
    expect(setVoiceBlocked(card(), { ...ctx, projectId: null })).toContain('打开一部剧');
  });

  it('引擎不符 → 说明会把引擎一起切过去', () => {
    expect(setVoiceBlocked(card({ engine: 'edge' }), ctx)).toContain('Edge');
  });

  it('归档的卡永远不给设', () => {
    expect(setVoiceBlocked(card({ archived_at: 9 }), ctx)).toContain('归档');
  });
});

describe('suitsEngine / sortCards', () => {
  it('没选引擎时任何卡都算对得上（保留「先挑卡再定引擎」的用法）', () => {
    expect(suitsEngine(card(), '')).toBe(true);
    expect(suitsEngine(card(), 'edge')).toBe(false);
  });

  it('能用的排前面，同档按新建时间倒序', () => {
    const bad = card({ id: 'a', usable: false, created_at: 300 });
    const fresh = card({ id: 'b', created_at: 200 });
    const old = card({ id: 'c', created_at: 100 });
    expect(sortCards([bad, old, fresh]).map((item) => item.id)).toEqual(['b', 'c', 'a']);
  });
});

describe('canonicalEngine · 旧家族名归一', () => {
  it('kokoro/indextts2 等家族名归到本地配音引擎', () => {
    expect(canonicalEngine('kokoro')).toBe('audiocpp');
    expect(canonicalEngine('indextts2')).toBe('audiocpp');
    expect(canonicalEngine('index_tts2')).toBe('audiocpp');
    expect(engineLabel('kokoro')).toBe('本地配音');
  });

  it('未知引擎原样保留，不猜不换', () => {
    expect(canonicalEngine('some_new_engine')).toBe('some_new_engine');
  });
});

describe('humanizeSourceNote · 来源行去掉底层运行时名', () => {
  it('整段移除纯运行时/格式括号，保留模型名、许可与用途', () => {
    const raw = 'Kokoro-82M-v1.1-zh (audio.cpp GGUF) · Apache-2.0 · 自用（模型自带音色）';
    expect(humanizeSourceNote(raw)).toBe(
      'Kokoro-82M-v1.1-zh · Apache-2.0 · 自用（模型自带音色）',
    );
  });

  it('没有运行时名的来源串原样保留（模型专名里的 GGUF 不动）', () => {
    const raw = 'Kokoro-82M-GGUF · Apache-2.0 · 直用（模型自带音色）';
    expect(humanizeSourceNote(raw)).toBe(raw);
  });

  it('裸出现的运行时名换成产品说法；空串安全返回空', () => {
    expect(humanizeSourceNote('由 audio.cpp 提供')).toContain('本地语音引擎');
    expect(humanizeSourceNote('由 audio.cpp 提供')).not.toMatch(/audio\.cpp/i);
    expect(humanizeSourceNote('')).toBe('');
    expect(humanizeSourceNote('   ')).toBe('');
  });

  it('括号里同时有许可信息时不整段删除，只替换运行时名并保住许可', () => {
    const out = humanizeSourceNote('Kokoro（audio.cpp · Apache-2.0）');
    expect(out).toContain('Apache-2.0');
    expect(out).not.toMatch(/audio\.cpp/i);
  });

  it('删除中间括号后不留下重复分隔符', () => {
    const out = humanizeSourceNote('Kokoro · (audio.cpp GGUF) · Apache-2.0');
    expect(out).toBe('Kokoro · Apache-2.0');
  });
});

describe('voiceGroup · 资源库分组', () => {
  it('参考音（导入/本剧提取）归「我的克隆」', () => {
    expect(voiceGroup(card({ kind: 'reference', source: 'auto' }))).toBe('clone');
  });

  it('本地引擎预设归「本地音色」', () => {
    expect(voiceGroup(card({ kind: 'preset.local', source: 'builtin' }))).toBe('local');
  });

  it('旧 kokoro 预设即使被回填误标成云端，也按归一引擎归本地', () => {
    const legacy = card({
      engine: 'kokoro',
      kind: 'preset.cloud',
      source: 'auto',
      volatile: true,
    });
    expect(voiceGroup(legacy)).toBe('local');
  });

  it('Edge/百炼等在线预设归「云端音色」', () => {
    expect(voiceGroup(card({ engine: 'edge', kind: 'preset.cloud' }))).toBe('cloud');
    expect(voiceGroup(card({ engine: 'cosyvoice_cloud', kind: 'preset.cloud' }))).toBe('cloud');
  });
});
