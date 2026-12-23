/** 概览五块的文案派生：一条断言一个口径，别让句子散回组件里。 */
import { describe, expect, it } from 'vitest';
import type { NarrationPlan, OverviewNarrative, ProjectOverview, StoryCharacter } from '@dramaclip/protocol';
import {
  CAST_LIMIT,
  castMeta,
  gapItems,
  gapLines,
  genreView,
  narrativeView,
  overviewPrimaryAction,
  planSummary,
  progressLine,
  readyPlanCount,
  completedExportCount,
  recentPlans,
  stepIsOnPage,
  stepPath,
  storylineItems,
  topCast,
  unnamedCharacterCount,
} from '../overviewView';

function character(extra: Partial<StoryCharacter>): StoryCharacter {
  return {
    canonical: '角色A',
    named: false,
    labels: [],
    episodes: [1],
    seconds: 1,
    first_seen: null,
    evidence: [],
    ...extra,
  };
}

function narrative(extra: Partial<OverviewNarrative>): OverviewNarrative {
  return {
    state: 'ready',
    logline: null,
    throughline: null,
    basis_episodes: [],
    stale: null,
    failure: null,
    at: null,
    ...extra,
  };
}

function overview(extra: Partial<ProjectOverview> = {}): ProjectOverview {
  return {
    project: {
      id: 'p1',
      name: '测试剧',
      source_path: 'D:/x',
      status: 'created',
      created_at: 0,
      episode_count: 10,
      analyzed_count: 6,
      settings: {},
    },
    analyzed_numbers: [1, 2, 3, 4, 5, 6],
    pending_episodes: [7, 8, 9, 10],
    genre: '逆袭',
    bible: null,
    narrative: narrative({}),
    next_step: { kind: 'analysis', label: '继续分析第 7 集', reason: '还有 4 集没分析' },
    ...extra,
  };
}

describe('关键人物', () => {
  it('按开口时长取前 5，不按集数', () => {
    const cast = topCast([
      character({ canonical: '少', seconds: 2, episodes: [1, 2, 3, 4, 5, 6] }),
      character({ canonical: '多', seconds: 99, episodes: [1] }),
    ]);
    expect(cast.map((c) => c.canonical)).toEqual(['多', '少']);
    expect(topCast(Array.from({ length: 9 }, (_, i) => character({ seconds: i })))).toHaveLength(
      CAST_LIMIT,
    );
  });

  it('代称直说「未命名」，认得的给集数', () => {
    expect(castMeta(character({ canonical: '角色A', named: false, episodes: [1, 3] }))).toBe(
      '未命名 · 2 集',
    );
    expect(castMeta(character({ canonical: '石头', named: true, episodes: [1, 2] }))).toBe(
      '2 集有戏',
    );
  });

  it('未命名计数覆盖全量人物，不受前 5 截断影响', () => {
    const many = Array.from({ length: 9 }, (_, i) =>
      character({ canonical: `C${String(i)}`, named: i % 2 === 0, seconds: i }),
    );
    expect(unnamedCharacterCount(many)).toBe(4);
    expect(unnamedCharacterCount(null)).toBe(0);
    expect(unnamedCharacterCount(undefined)).toBe(0);
  });
});

describe('进度与缺口', () => {
  it('进度用聚合字段，不数数组长度', () => {
    expect(progressLine(overview())).toBe('已分析 6/10 集');
  });

  it('缺口最多 3 条，第一条说的是没分析的集', () => {
    const gaps = gapLines(
      overview({
        bible: { present: true, stale: true },
        narrative: narrative({ state: 'failed', failure: '集号不在范围内' }),
      }),
    );
    expect(gaps).toHaveLength(3);
    expect(gaps[0]).toContain('还有 4 集没分析');
    expect(gaps[1]).toContain('档案已过期');
    expect(gaps[2]).toContain('梗概没生成');
  });

  it('缺口带状态档：坏的标 error，旧的标 warning（不再全是同一种灰字）', () => {
    const gaps = gapItems(
      overview({
        bible: { present: true, stale: true },
        narrative: narrative({ state: 'failed', failure: '集号不在范围内' }),
      }),
    );
    expect(gaps.map((gap) => gap.tone)).toEqual(['warning', 'warning', 'error']);
    // 文字与老出口一致：tone 只是加了判决，没改句子
    expect(gaps.map((gap) => gap.text)).toEqual(
      gapLines(
        overview({
          bible: { present: true, stale: true },
          narrative: narrative({ state: 'failed', failure: '集号不在范围内' }),
        }),
      ),
    );
  });

  it('齐了就不编缺口', () => {
    expect(
      gapLines(
        overview({
          pending_episodes: [],
          bible: { present: true, stale: false },
          narrative: narrative({ state: 'ready', logline: '一句话' }),
        }),
      ),
    ).toEqual([]);
  });
});

describe('梗概三态与过期', () => {
  it('未配置就说先去配置，不给假按钮', () => {
    const view = narrativeView(narrative({ state: 'unavailable' }));
    expect(view.text).toContain('配好文本模型');
    expect(view.actionLabel).toBeNull();
  });

  it('为空时给「生成梗概」，失败时给原因与「重试」', () => {
    expect(narrativeView(narrative({ state: 'empty' })).actionLabel).toBe('生成梗概');
    const failed = narrativeView(narrative({ state: 'failed', failure: '端点超时' }));
    expect(failed.text).toBe('端点超时');
    expect(failed.actionLabel).toBe('重试');
  });

  it('有梗概时带「依据第 N 集」，过期由状态位另说', () => {
    const view = narrativeView(
      narrative({ logline: '被退婚的姑娘把摊子支到对家门口', basis_episodes: [1, 2], stale: true }),
    );
    expect(view.text).toContain('摊子');
    expect(view.basis).toBe('依据：已分析第 1、2 集');
  });
});

describe('题材与下一步', () => {
  it('第 1 集没判定就说未判定，不拿别的集顶替', () => {
    expect(genreView(overview({ genre: null })).text).toBe('未判定');
    expect(genreView(overview({ genre: '逆袭' })).hint).toContain('选题');
  });

  it('下一步只落到四段之一，加素材留在本页', () => {
    expect(stepPath('p1', { kind: 'analysis', label: '', reason: '' })).toBe(
      '/drama/p1?focus=analysis',
    );
    expect(stepPath('p1', { kind: 'export', label: '', reason: '' })).toBe(
      '/drama/p1?focus=export',
    );
    expect(stepIsOnPage({ kind: 'intake', label: '去加素材', reason: '' })).toBe(true);
  });

  it('旧出片动作在五段式 IA 中先进审查方案', () => {
    expect(
      overviewPrimaryAction('p1', { kind: 'export', label: '去出片', reason: '已有方案' }),
    ).toEqual({ label: '审查方案', path: '/drama/p1?focus=review' });
  });
});

describe('概览 KPI 与最近方案', () => {
  const plan = (id: string, status: 'ready' | 'draft', createdAt: number): NarrationPlan => ({
    id,
    project_id: 'p1',
    narration_mode: 'cross_narration',
    episode_ids: ['e1', 'e2'],
    plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [] },
    status,
    created_at: createdAt,
    angle: '',
  });

  it('方案与成片计数只认真实完成态，缺账返回 null', () => {
    expect(readyPlanCount(null)).toBeNull();
    expect(readyPlanCount([plan('a', 'ready', 1), plan('b', 'draft', 2)])).toBe(1);
    expect(completedExportCount(null)).toBeNull();
    expect(
      completedExportCount([
        { id: 'j1', status: 'completed' },
        { id: 'j2', status: 'failed' },
      ] as never),
    ).toBe(1);
  });

  it('最近方案按创建时间倒序，摘要给取材集数和状态', () => {
    const items = [plan('old', 'ready', 1), plan('new', 'draft', 2)];
    expect(recentPlans(items).map((item) => item.id)).toEqual(['new', 'old']);
    expect(planSummary(plan('old', 'ready', 1))).toBe('取材 2 集 · 可审查');
  });
});

describe('概览故事档案：故事线只读聚合', () => {
  const rawPlan = (
    id: string,
    angle: string,
    createdAt: number,
    storyline: unknown,
  ): NarrationPlan => ({
    id,
    project_id: 'p1',
    narration_mode: 'raw_clip',
    episode_ids: ['e1', 'e2'],
    plan_data: {
      mode: 'raw_clip',
      timeline: [],
      narration_texts: [],
      ...(storyline !== undefined ? { storyline } : {}),
    },
    status: 'ready',
    created_at: createdAt,
    angle,
  });

  it('取纯原片方案的最新故事线、同名同结尾去重、旧行/无故事线跳过', () => {
    const items = [
      rawPlan('old', '暗格辨认', 1, {
        beats: [{ episode: 1, quote: '胎记在左手' }],
        climax: { episode: 4, quote: '这就是当年抱错的证据，你自己看！' },
        ending: { episode: 4, quote: '那我的亲生女儿到底在哪？' },
        windows: [
          { episode: 1, quote: '胎记在左手', start: 0, end: 3, role: 'beat' },
          { episode: 4, quote: '这就是当年抱错的证据，你自己看！', start: 10, end: 14, role: 'climax' },
          { episode: 4, quote: '那我的亲生女儿到底在哪？', start: 20, end: 23, role: 'ending' },
        ],
      }),
      rawPlan('new', '暴雨送餐', 3, {
        climax: { episode: 17, quote: '这一巴掌你受不起' },
        ending: { episode: 20, quote: '你根本不是个送餐的' },
        windows: [
          { episode: 17, quote: '这一巴掌你受不起', start: 0, end: 4, role: 'climax' },
          { episode: 20, quote: '你根本不是个送餐的', start: 8, end: 11, role: 'ending' },
        ],
      }),
      rawPlan('dup', '暴雨送餐', 2, {
        climax: { episode: 17, quote: '这一巴掌你受不起' },
        ending: { episode: 20, quote: '你根本不是个送餐的' },
        windows: [{ episode: 17, quote: '这一巴掌你受不起', start: 0, end: 4, role: 'climax' }],
      }),
      rawPlan('legacy', '旧角度', 5, undefined),
    ];
    const got = storylineItems(items);
    expect(got.map((item) => item.name)).toEqual(['暴雨送餐', '暗格辨认']);
    expect(got[0]?.episodes).toEqual([17, 20]);
    expect(got[0]?.climax).toBe('这一巴掌你受不起');
    expect(got[1]?.episodes).toEqual([1, 4]);
    expect(got[1]?.ending).toBe('那我的亲生女儿到底在哪？');
  });

  it('方案账缺失或没有纯原片故事线时返回空表', () => {
    expect(storylineItems(null)).toEqual([]);
    expect(storylineItems([rawPlan('plain', '无故事线', 1, undefined)])).toEqual([]);
  });
});
