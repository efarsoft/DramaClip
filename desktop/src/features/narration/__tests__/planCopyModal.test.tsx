// @vitest-environment jsdom
/**
 * 「完整文案」弹窗的数据源：只拉本方案涉及的集，不再走全量 analysis.results。
 *
 * 后者一次拖回全剧 ASR + 画面轨，正是 16MB 传输上限 / 首屏卡死事故的最后残留
 * 入口（2026-12-09 审查 §4-P1-5）。这条测试钉住的不是渲染结果，而是**调用面**：
 * 弹窗一旦有人把数据源改回去，results 会被调到，当场红。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';

const mocks = vi.hoisted(() => ({
  episodes: vi.fn(),
  episodeDetail: vi.fn(),
  results: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: {
    episodes: mocks.episodes,
    episodeDetail: mocks.episodeDetail,
    results: mocks.results,
  },
  mediaUrl: (path: string) => path,
  narrationApi: {},
}));

import { PlanCard } from '../PlanCard';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function plan(): NarrationPlan {
  return {
    id: 'p1',
    project_id: 'proj',
    narration_mode: 'cross_narration',
    episode_ids: ['e1', 'e2'],
    plan_data: {
      mode: 'cross_narration',
      timeline: [
        { episode_id: 'e1', start: 0, end: 5, audio: 'narration' },
        { episode_id: 'e2', start: 0, end: 5, audio: 'original' },
      ],
      narration_texts: [{ id: 'n0', text: '钩子文案。' }],
    },
    status: 'ready',
    created_at: 0,
    angle: '角度',
  };
}

function renderCard() {
  return render(
    <PlanCard
      plan={plan()}
      checked={false}
      recommended={false}
      onToggle={() => undefined}
      onReroll={() => undefined}
    />,
  );
}

it('弹窗只调 episodes + episodeDetail，从不调全量 results', async () => {
  mocks.episodes.mockResolvedValue({
    episodes: [
      { episode_id: 'e1', episode_number: 1 },
      { episode_id: 'e2', episode_number: 2 },
      { episode_id: 'e3', episode_number: 3 },
    ],
  });
  mocks.episodeDetail.mockResolvedValue({ asr_segments: [] });

  renderCard();
  fireEvent.click(screen.getByText('文案'));

  await waitFor(() => { expect(mocks.episodeDetail).toHaveBeenCalled(); });

  // 本方案只涉及 e1、e2：全剧第三集 e3 不该被拉，全量 results 更不该被碰
  await waitFor(() => {
    const asked = mocks.episodeDetail.mock.calls.map((call) => String(call[0])).sort();
    expect(asked).toEqual(['e1', 'e2']);
  });
  expect(mocks.results).not.toHaveBeenCalled();
  expect(mocks.episodes).toHaveBeenCalledWith('proj');
});

it('单集详情失败只退该集旁白视图，不挡整个弹窗', async () => {
  mocks.episodes.mockResolvedValue({
    episodes: [
      { episode_id: 'e1', episode_number: 1 },
      { episode_id: 'e2', episode_number: 2 },
    ],
  });
  mocks.episodeDetail.mockImplementation((id: string) =>
    id === 'e1'
      ? Promise.resolve({
          asr_segments: [{ start: 1, end: 2, text: '台词一' }],
        })
      : Promise.reject(new Error('boom')),
  );

  renderCard();
  fireEvent.click(screen.getByText('文案'));

  // 弹窗照常开：失败集退成「（无台词转写）」占位，旁白行照读 plan 的文本
  await waitFor(() => { expect(screen.getByText('（无台词转写）')).toBeTruthy(); });
  expect(screen.getAllByText('钩子文案。').length).toBeGreaterThan(0);
  expect(mocks.results).not.toHaveBeenCalled();
});