// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { StoryBibleBlock } from '../StoryBibleBlock';

const { storyBible, rebuildStoryBible } = vi.hoisted(() => ({
  storyBible: vi.fn(),
  rebuildStoryBible: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: {
    storyBible,
    rebuildStoryBible,
  },
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderBlock() {
  return render(
    <AntdApp>
      <StoryBibleBlock projectId="p1" />
    </AntdApp>,
  );
}

it('展示 OCR 称谓线索并明确未绑定说话人', async () => {
  storyBible.mockResolvedValue({
    present: true,
    stale: false,
    payload: {
      analyzed_episodes: 1,
      characters: [],
      character_clues: [
        {
          name: '嫂子',
          basis: 'subtitle_prefix',
          confidence: 'medium',
          speaker_binding: false,
          count: 1,
          episodes: [5],
          first_seen: '第5集 12.0s',
          evidence: [
            {
              episode: 5,
              start: 12,
              end: 13.2,
              kind: 'subtitle_prefix',
              text: '嫂子：你来了',
            },
          ],
        },
      ],
    },
  });

  renderBlock();

  await waitFor(() => {
    expect(screen.getByText(/字幕人物线索/)).toBeTruthy();
  });
  expect(screen.getByText(/嫂子/)).toBeTruthy();
  expect(screen.getByText(/不会自动绑定说话人/)).toBeTruthy();
  expect(screen.getByTitle(/嫂子：你来了/)).toBeTruthy();
});

it('没有线索时不渲染线索区', async () => {
  storyBible.mockResolvedValue({
    present: true,
    stale: false,
    payload: { analyzed_episodes: 1, characters: [], character_clues: [] },
  });

  renderBlock();

  await waitFor(() => {
    expect(screen.getByRole('button', { name: '重算档案' })).toBeTruthy();
  });
  expect(screen.queryByText(/字幕人物线索/)).toBeNull();
});
