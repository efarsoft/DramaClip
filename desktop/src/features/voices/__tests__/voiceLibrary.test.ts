// @vitest-environment jsdom
/** 音色卡显示口径：徽章四档、来源行、能不能「设为旁白」——判据一处写、三处共用。 */
import { describe, expect, it } from 'vitest';
import type { VoiceProfileView } from '@dramaclip/protocol';
import {
  badgeOf,
  canonicalEngine,
  engineLabel,
  kindLabel,
  metaLine,
  setVoiceBlocked,
  sortCards,
  suitsEngine,
  voiceGroup,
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

describe('metaLine · 列表副标题', () => {
  it('克隆行只留来源与时长（分组已表达「克隆/本地」，不重复堆引擎大类）', () => {
    expect(metaLine(card())).toBe('本剧提取 · 12.4s');
  });

  it('拿不到时长就省掉这一段，不写 0.0s', () => {
    expect(metaLine(card({ qc: {} }))).toBe('本剧提取');
  });

  it('内置本地预设：说清是模型自带音色并带时长', () => {
    const builtin = card({ source: 'builtin', kind: 'preset.local', engine: 'audiocpp' });
    expect(metaLine(builtin)).toBe('模型自带音色 · 12.4s');
  });

  it('云端预设：标成在线音色而不是本地时长', () => {
    const cloud = card({
      source: 'cloud_seed',
      kind: 'preset.cloud',
      engine: 'edge',
      qc: {},
      volatile: true,
    });
    expect(metaLine(cloud)).toBe('Edge在线音色');
  });

  it('云端预设的形态自己就带着代价：直用·云端', () => {
    expect(kindLabel('preset.cloud')).toBe('直用·云端');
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
