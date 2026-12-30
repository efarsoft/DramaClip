// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { StoryUnderstandingBlock } from '../StoryUnderstandingBlock';
import { storyUnderstandingNote } from '../storyUnderstanding';

const {
  storyUnderstanding,
  rebuildStoryUnderstanding,
  exportStoryUnderstanding,
  revealInFolder,
} = vi.hoisted(() => ({
  storyUnderstanding: vi.fn(),
  rebuildStoryUnderstanding: vi.fn(),
  exportStoryUnderstanding: vi.fn(),
  revealInFolder: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: {
    storyUnderstanding,
    rebuildStoryUnderstanding,
    exportStoryUnderstanding,
  },
  revealInFolder,
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderBlock() {
  return render(
    <AntdApp>
      <StoryUnderstandingBlock projectId="p1" />
    </AntdApp>,
  );
}

const PAYLOAD = {
  schema: 'story-understanding-v1',
  model: 'evidence-v1',
  llm_used: false,
  title: '测试剧',
  analyzed_episodes: 2,
  total_episodes: 2,
  genre: {
    value: '都市',
    kind: 'source',
    confidence: 1,
    episodes: [1, 2],
    evidence: [{ episode: 1, genre: '都市', source: 'episode_analysis.genre' }],
    all: [{ value: '都市', episodes: [1, 2], count: 2 }],
  },
  motifs: [
    {
      id: 'revenge',
      label: '复仇',
      kind: 'candidate',
      confidence: 0.5,
      episodes: [2],
      evidence: [
        { episode: 2, t: 30.5, text: '我要你血债血偿', source: 'ocr', keyword: '血债血偿' },
      ],
    },
  ],
  characters: [
    {
      canonical: '角色A',
      named: false,
      role: '主角',
      kind: 'candidate',
      rank: 1,
      role_note: '按开口时长排序',
      labels: ['SPK_1'],
      episodes: [1, 2],
      seconds: 42.5,
      first_seen: '第1集 0.5s',
      evidence: [{ episode: 1, t: 0.5, text: '你终于来了', source: 'asr' }],
    },
  ],
  characters_total: 1,
  characters_truncated: 0,
  episodes: [
    {
      no: 1,
      name: '第1集',
      genre: '都市',
      dialogue_source: 'ocr',
      timeline_source: 'asr',
      sources: { ocr_segments: true, asr_segments: true, visual_track: true },
      metrics: {
        duration_s: 90,
        dialogue_lines: 12,
        speech_seconds: 40,
        speech_ratio: 0.44,
        chars_per_second: 3.2,
        first_voice_at: 0.5,
        scene_count: 4,
        avg_shot_s: 2.5,
        long_shot_ratio: 0.1,
        frame_count: 10,
        closing_gap_s: 1.8,
      },
      beats: {
        opening: { episode: 1, t: 0.5, end: 4, text: '你终于来了', source: 'asr' },
        conflict: { episode: 1, t: 20, text: '你给我滚', source: 'ocr' },
        climax: { episode: 1, t: 60, text: '我要你血债血偿', source: 'ocr' },
        ending: { episode: 1, t: 85, text: '明天你就知道了', source: 'ocr' },
      },
      ending_hook: {
        kind: 'threat',
        label: '放狠话',
        confidence: 0.8,
        rule: '尾句含威胁词',
        candidate: true,
        gap_s: 1.8,
        evidence: { episode: 1, t: 85, text: '明天你就知道了', source: 'ocr' },
      },
      unknown: [],
    },
  ],
  patterns: {
    ending_hooks: {
      candidate: true,
      total: 1,
      distribution: [{ kind: 'threat', label: '放狠话', count: 1, share: 1, episodes: [1] }],
      dominant: { kind: 'threat', label: '放狠话', count: 1, share: 1, episodes: [1] },
    },
    climax_points: {
      candidate: true,
      count: 1,
      points: [{ episode: 1, t: 60, text: '我要你血债血偿', source: 'ocr' }],
    },
    closing_gaps: { candidate: true, threshold_s: 1.2, count: 1, episodes: [1] },
    long_shots: { candidate: true, threshold_s: 4, count: 0, episodes: [] },
    unknowns_by_metric: [],
  },
  unknowns: [{ scope: '第1集', reason: 'climax 缺少高光与冲突分，未测' }],
  sources: { analyzed_episodes: 2 },
  thresholds: { long_shot_s: 4, hook_gap_s: 1.2, min_speak_s: 1 },
};

it('状态文案覆盖读不到/未生成/可用/过期三态', () => {
  expect(storyUnderstandingNote(null)).toContain('读不到');
  expect(storyUnderstandingNote({ present: false, stale: null })).toContain('还没生成');
  expect(
    storyUnderstandingNote({ present: true, stale: false, payload: PAYLOAD }),
  ).toBe('故事理解：2 集 · 1 个母题候选');
  expect(
    storyUnderstandingNote({ present: true, stale: true, payload: PAYLOAD }),
  ).toContain('分析更新过，建议重算');
});

it('已生成时展示题材/母题/人物/节拍证据，并可导出打开目录', async () => {
  storyUnderstanding.mockResolvedValue({ present: true, stale: false, payload: PAYLOAD });
  exportStoryUnderstanding.mockResolvedValue({
    ok: true,
    dir: 'D:/data/exports/story/测试剧',
    md_path: 'D:/data/exports/story/测试剧/测试剧_故事理解报告.md',
    json_path: 'D:/data/exports/story/测试剧/测试剧_故事理解.json',
  });

  renderBlock();

  await waitFor(() => {
    expect(screen.getByText(/2 集 · 1 个母题候选/)).toBeTruthy();
  });
  expect(screen.getByText(/只读：不覆盖故事档案与人物映射/)).toBeTruthy();
  expect(screen.getByText(/都市/)).toBeTruthy();
  expect(screen.getByText(/复仇/)).toBeTruthy();
  expect(screen.getByText(/角色A/)).toBeTruthy();
  expect(screen.getAllByTitle(/我要你血债血偿/).length).toBeGreaterThanOrEqual(1);

  fireEvent.click(screen.getByRole('button', { name: '导出报告' }));
  await waitFor(() => {
    expect(exportStoryUnderstanding).toHaveBeenCalledWith('p1');
    expect(revealInFolder).toHaveBeenCalledWith('D:/data/exports/story/测试剧');
  });
});

it('未生成时导出禁用，点击生成会重算并展示结果', async () => {
  storyUnderstanding.mockResolvedValue({ present: false, stale: null });
  rebuildStoryUnderstanding.mockResolvedValue({ present: true, stale: false, payload: PAYLOAD });

  renderBlock();

  await waitFor(() => {
    expect(screen.getByText(/还没生成/)).toBeTruthy();
  });
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '导出报告' }).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: '生成理解' }));
  await waitFor(() => {
    expect(rebuildStoryUnderstanding).toHaveBeenCalledWith('p1');
    expect(screen.getByText(/2 集 · 1 个母题候选/)).toBeTruthy();
  });
});

it('读取失败时静默显示读不到，不影响出片', async () => {
  storyUnderstanding.mockRejectedValue(new Error('old service'));

  renderBlock();

  await waitFor(() => {
    expect(screen.getByText(/读不到（不影响出片）/)).toBeTruthy();
  });
});
