// @vitest-environment node
/** analysisView 纯逻辑：缺音轨筛选（三态）、左栏高光计数。 */
import { describe, expect, it } from 'vitest';
import type { AnalysisResults, Episode } from '@dramaclip/protocol';
import { highlightCountsOf, missingAudioEpisodes } from '../analysisView';

function episode(id: string, hasAudio?: boolean | null): Episode {
  return {
    id,
    episode_number: 1,
    name: id,
    source_path: `D:/x/${id}.mp4`,
    status: 'pending',
    ...(hasAudio === undefined ? {} : { has_audio: hasAudio }),
  };
}

describe('缺音轨筛选（三态纪律）', () => {
  it('只有 has_audio === false 计入；null/缺省 = 未知不告警', () => {
    const episodes = [episode('a', false), episode('b', true), episode('c', null), episode('d')];
    expect(missingAudioEpisodes(episodes).map((item) => item.id)).toEqual(['a']);
  });
});

describe('左栏高光计数（按集分拆后的数据源纪律）', () => {
  it('取摘要计数：每集都有数，与「点没点开过详情」无关', () => {
    const results: AnalysisResults = {
      episodes: [
        {
          episode_id: 'a',
          episode_number: 1,
          status: 'done',
          asr_segment_count: 0,
          scene_count: 0,
          highlight_count: 6,
        },
        {
          episode_id: 'b',
          episode_number: 2,
          status: 'done',
          asr_segment_count: 0,
          scene_count: 0,
          highlight_count: 0,
        },
      ],
    };
    expect(highlightCountsOf(results)).toEqual({ a: 6, b: 0 });
    expect(highlightCountsOf(null)).toEqual({});
  });
});
