// @vitest-environment jsdom
/**
 * 人物卡（v0.2.8 2.2）：声纹自动识别的结果直接显示并生效，不让人确认；
 * 手改只改本集这一个键，人工建的跨集裸键原样保留。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { SpeakerMappingCard, personsOf } from '../SpeakerMappingCard';

type MappingReply = Promise<{ mapping: Record<string, string> }>;
const { speakerMapping } = vi.hoisted(() => ({
  speakerMapping: vi.fn<(projectId: string, mapping?: Record<string, string>) => MappingReply>(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: {
    speakerMapping,
    rebuildSpeakers: vi.fn(),
    status: vi.fn(),
    characterSuggestions: vi.fn(() => Promise.resolve({ suggestions: [] })),
    characterResolve: vi.fn(),
    characterAdopt: vi.fn(),
    characterDismiss: vi.fn(),
    // 档案块要读状态：本文件只关心人物行，档案一律"还没建"，不让它插话。
    storyBible: vi.fn(() => Promise.resolve({ present: false, stale: null })),
    rebuildStoryBible: vi.fn(() => Promise.resolve({ present: false, stale: null })),
  },
}));

afterEach(() => {
  cleanup();
  speakerMapping.mockReset();
});

function renderCard(mapping: Record<string, string>, episodeNumber = 9) {
  speakerMapping.mockResolvedValue({ mapping });
  return render(
    <AntdApp>
      <SpeakerMappingCard
        projectId="p1"
        episodeNumber={episodeNumber}
        labels={['角色A', '角色B']}
        mapping={mapping}
        onMapping={vi.fn()}
        onSaved={vi.fn()}
      />
    </AntdApp>,
  );
}

it('人物表按名字归并带集号的键，集多的在前', () => {
  expect(
    personsOf({ '1|角色A': '石头', '9|角色B': '石头', '3|角色A': '角色2', 角色C: '人工名' }),
  ).toEqual([
    { name: '石头', episodes: [1, 9] },
    { name: '角色2', episodes: [3] },
  ]);
});

it('自动识别结果直接显示，不需要人工确认', async () => {
  renderCard({ '9|角色A': '石头', '9|角色B': '角色2' });
  expect(await screen.findByDisplayValue('石头')).toBeTruthy();
  expect(screen.getByDisplayValue('角色2')).toBeTruthy();
  expect(screen.getByText(/自动识别 2 人/)).toBeTruthy();
  expect(screen.getAllByText(/第9集自动识别/).length).toBe(2);
});

it('改本集名字只写本集键，别集同标签不动', async () => {
  const mapping = { '1|角色A': '石头', '9|角色A': '石头', '9|角色B': '角色2' };
  renderCard(mapping);
  const input = await screen.findByDisplayValue('石头');
  fireEvent.change(input, { target: { value: '石磊' } });
  fireEvent.blur(input);
  await waitFor(() => {
    expect(speakerMapping).toHaveBeenLastCalledWith('p1', {
      '1|角色A': '石头',
      '9|角色A': '石磊',
      '9|角色B': '角色2',
    });
  });
});

it('人工跨集裸键原样保留、单独标注，不会被本集保存吃掉', async () => {
  const mapping = { 角色A: '人工定的名字', '9|角色B': '角色2' };
  renderCard(mapping);
  expect(await screen.findByText(/跨集人工指定：角色A→人工定的名字/)).toBeTruthy();
  const input = screen.getByDisplayValue('人工定的名字');
  fireEvent.change(input, { target: { value: '还是人工名' } });
  fireEvent.blur(input);
  await waitFor(() => {
    expect(speakerMapping).toHaveBeenLastCalledWith('p1', {
      角色A: '人工定的名字',
      '9|角色B': '角色2',
      '9|角色A': '还是人工名',
    });
  });
});
