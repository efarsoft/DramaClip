// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { Episode } from '@dramaclip/protocol';
import { EpisodeScopeCard } from '../EpisodeScopeCard';

const EPISODES: Episode[] = [
  { id: 'e1', episode_number: 1, name: '', source_path: '1.mp4', status: 'done' },
  { id: 'e2', episode_number: 2, name: '', source_path: '2.mp4', status: 'done' },
];

it('手动选择弹窗按已分析集渲染，确认后回传新的取材 ID', () => {
  const onChange = vi.fn();
  render(
    <EpisodeScopeCard
      episodes={EPISODES}
      scope={{ type: 'manual', ids: ['e1', 'e2'] }}
      onChange={onChange}
    />,
  );

  fireEvent.click(screen.getByRole('button', { name: '选择剧集' }));
  fireEvent.click(screen.getByRole('checkbox', { name: /第 1 集/ }));
  fireEvent.click(screen.getByRole('button', { name: /确\s*定/ }));

  expect(onChange).toHaveBeenCalledWith({ type: 'manual', ids: ['e2'] });
});

it('未完成分析的集不进入手动候选，并显示不可选数量', () => {
  const episodes = [
    ...EPISODES,
    { id: 'e3', episode_number: 3, name: '', source_path: '3.mp4', status: 'pending' } as Episode,
  ];
  render(
    <EpisodeScopeCard
      episodes={episodes}
      scope={{ type: 'all' }}
      onChange={() => undefined}
    />,
  );

  expect(screen.getByText(/1 集未完成分析/)).toBeTruthy();
});
