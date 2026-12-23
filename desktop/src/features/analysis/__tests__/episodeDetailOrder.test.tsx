// @vitest-environment jsdom
/**
 * 单集详情信息顺序：分析完成后先看到「谁在什么时候说了什么」，
 * 人物改名/曲线等管理与分析信号顺移其后。防止台词卡被再次挪到长卡片堆底部。
 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import type { AnalysisPageState, Episode } from '@dramaclip/protocol';
import { EpisodeDetail } from '../EpisodeDetail';

vi.mock('../../../services/client', () => ({
  analysisApi: {
    speakerMapping: vi.fn(() => Promise.resolve({ mapping: {} })),
    rebuildSpeakers: vi.fn(),
    resyncSemantic: vi.fn(),
    status: vi.fn(),
    characterSuggestions: vi.fn(() => Promise.resolve({ suggestions: [] })),
    characterResolve: vi.fn(),
    characterResolveAi: vi.fn(),
    characterAdopt: vi.fn(),
    characterDismiss: vi.fn(),
    storyBible: vi.fn(() => Promise.resolve({ present: false, stale: null })),
    rebuildStoryBible: vi.fn(),
  },
  rpc: vi.fn(),
  revealInFolder: vi.fn(),
  mediaUrl: (path: string) => path,
}));

// 冲突曲线可能读 canvas 上下文；jsdom 不实现绘制，给个空实现避免挂载抛错。
HTMLCanvasElement.prototype.getContext = vi.fn(() => null) as never;

afterEach(() => {
  cleanup();
});

const episode: Episode = {
  id: 'a',
  episode_number: 1,
  name: '第1集',
  source_path: 'D:/x/a.mp4',
  status: 'done',
};

const results = {
  asr_segments: {
    a: [{ start: 0, end: 1, text: '一句足够独特的台词XYZ', speaker: 'S01' }],
  },
  highlights: {},
  conflict_scores: {},
  visual_tracks: {},
  characters: {},
  episodes: [],
} as unknown as AnalysisPageState;

it('台词卡排在本集人物改名管理之前', async () => {
  render(
    <AntdApp>
      <EpisodeDetail
        projectId="p1"
        episodes={[episode]}
        activeEpisodeId="a"
        results={results}
        onReload={vi.fn()}
      />
    </AntdApp>,
  );

  const line = await screen.findByText('一句足够独特的台词XYZ');
  const renameButton = await screen.findByRole('button', { name: '批量改名' });

  // DOCUMENT_POSITION_FOLLOWING：改名按钮在台词节点之后（台词更靠上）。
  expect(line.compareDocumentPosition(renameButton) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
});
