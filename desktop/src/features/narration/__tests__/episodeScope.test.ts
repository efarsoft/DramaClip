import { describe, expect, it } from 'vitest';
import type { Episode } from '@dramaclip/protocol';
import {
  ALL_EPISODE_SCOPE,
  episodeIdsForScope,
  hasEpisodeGap,
  scopeFromEpisodeIds,
  scopeProblem,
  scopeSummary,
} from '../episodeScope';

function episode(id: string, number: number, status = 'done'): Episode {
  return {
    id,
    episode_number: number,
    name: '',
    source_path: `${id}.mp4`,
    status,
  };
}

const EPISODES = [
  episode('e3', 3),
  episode('e1', 1),
  episode('e2', 2, 'pending'),
  episode('e4', 4),
];

describe('episodeIdsForScope', () => {
  it('全部范围只取已完成集，并按集号而非输入顺序输出', () => {
    expect(episodeIdsForScope(EPISODES, ALL_EPISODE_SCOPE)).toEqual(['e1', 'e3', 'e4']);
  });

  it('前 N 集和最近 N 集都在已完成集序列上计算', () => {
    expect(episodeIdsForScope(EPISODES, { type: 'first', count: 2 })).toEqual(['e1', 'e3']);
    expect(episodeIdsForScope(EPISODES, { type: 'last', count: 2 })).toEqual(['e3', 'e4']);
  });

  it('区间按集号过滤，未完成集不会被偷偷纳入', () => {
    expect(episodeIdsForScope(EPISODES, { type: 'range', start: 2, end: 4 })).toEqual(['e3', 'e4']);
  });

  it('手动范围去重并恢复为项目集序', () => {
    expect(
      episodeIdsForScope(EPISODES, { type: 'manual', ids: ['e4', 'e1', 'e4', 'missing'] }),
    ).toEqual(['e1', 'e4']);
  });

  it('非法区间和空手动选择返回空集，由 problem 转成用户提示', () => {
    expect(episodeIdsForScope(EPISODES, { type: 'range', start: 4, end: 2 })).toEqual([]);
    expect(episodeIdsForScope(EPISODES, { type: 'manual', ids: [] })).toEqual([]);
    expect(scopeProblem(EPISODES, { type: 'manual', ids: [] })).toMatch(/至少选择一集/);
  });

  it('批次恢复的 ID 列表显示为手动范围，空列表回到全部', () => {
    expect(scopeFromEpisodeIds(['e1'])).toEqual({ type: 'manual', ids: ['e1'] });
    expect(scopeFromEpisodeIds(null)).toBe(ALL_EPISODE_SCOPE);
  });

  it('摘要明确区分集号区间和实际匹配数', () => {
    expect(scopeSummary(EPISODES, { type: 'range', start: 2, end: 4 })).toContain('匹配 2 集');
  });

  it('能识别长剧情不连续选择的断点', () => {
    expect(hasEpisodeGap(EPISODES, ['e1', 'e4'])).toBe(true);
    expect(hasEpisodeGap(EPISODES, ['e3', 'e4'])).toBe(false);
  });
});
