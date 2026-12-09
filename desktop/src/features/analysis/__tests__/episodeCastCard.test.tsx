// @vitest-environment jsdom
/** 本集人物表卡（只读）：真名优先、没证据回落集内标签、无样例台词不占行。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { EpisodeCastCard } from '../EpisodeDetail';
import type { EpisodeCastMember } from '@dramaclip/protocol';

afterEach(() => {
  cleanup();
});

function member(extra: Partial<EpisodeCastMember>): EpisodeCastMember {
  return { label: '角色A', name: null, segments: 3, sample: '', ...extra };
}

it('有真名的出真名，副位标集内标签与段数', () => {
  render(
    <EpisodeCastCard
      cast={[
        member({ name: '石头', segments: 63 }),
        member({ label: '角色B', name: null, segments: 20 }),
      ]}
    />,
  );
  expect(screen.getByText('石头')).toBeTruthy();
  expect(screen.getByText('角色A · 63 段')).toBeTruthy();
  expect(screen.getByText('2 人')).toBeTruthy();
});

it('没证据的回落集内标签，不重复出标签副位', () => {
  render(
    <EpisodeCastCard
      cast={[
        member({ label: '角色B', name: null, segments: 20 }),
        member({ label: '角色A', name: '石头', segments: 63, sample: '大哥：洗头不？' }),
      ]}
    />,
  );
  const fallback = screen.getByText('角色B');
  expect(fallback).toBeTruthy();
  expect(screen.getByText('20 段')).toBeTruthy();
  expect(screen.getByText('「大哥：洗头不？」')).toBeTruthy();
  // 空样例不渲染空引号行
  expect(screen.queryByText('「」')).toBeNull();
});
