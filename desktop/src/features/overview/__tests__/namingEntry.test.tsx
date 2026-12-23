// @vitest-environment jsdom
/**
 * 概览「关键人物」就近的跨集命名入口：
 * 未命名时按钮带数量强提示；打开抽屉承载建议与档案；采纳后广播改名事件，
 * 让概览自身与保活的分析页同源刷新（而不是只更新抽屉内部）。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { NamingEntry } from '../NamingEntry';
import { SPEAKER_MAPPING_CHANGED_EVENT } from '../../../services/speakerMappingEvents';

vi.mock('../../analysis/CharacterSuggestionsBlock', () => ({
  CharacterSuggestionsBlock: ({
    projectId,
    onApplied,
  }: {
    projectId: string;
    onApplied?: () => void;
  }) => (
    <div data-testid="suggestions" data-pid={projectId}>
      <button type="button" onClick={() => onApplied?.()}>
        apply-suggestion
      </button>
    </div>
  ),
}));

vi.mock('../../analysis/StoryBibleBlock', () => ({
  StoryBibleBlock: () => <div data-testid="bible-block" />,
}));

afterEach(() => {
  cleanup();
});

it('有未命名人物时按钮带数量，点击打开命名与档案抽屉', async () => {
  render(
    <AntdApp>
      <NamingEntry projectId="p1" unnamedCount={3} />
    </AntdApp>,
  );

  fireEvent.click(screen.getByRole('button', { name: /跨集命名（3 位未命名）/ }));

  const suggestions = await screen.findByTestId('suggestions');
  expect(suggestions.dataset.pid).toBe('p1');
  expect(screen.getByTestId('bible-block')).toBeTruthy();
});

it('全部已命名时退化为普通「全剧命名与档案」入口', () => {
  render(
    <AntdApp>
      <NamingEntry projectId="p1" unnamedCount={0} />
    </AntdApp>,
  );
  expect(screen.getByRole('button', { name: '全剧命名与档案' })).toBeTruthy();
});

it('采纳建议后广播本项目改名事件', async () => {
  const handler = vi.fn();
  window.addEventListener(SPEAKER_MAPPING_CHANGED_EVENT, handler);

  render(
    <AntdApp>
      <NamingEntry projectId="p1" unnamedCount={1} />
    </AntdApp>,
  );

  fireEvent.click(screen.getByRole('button', { name: /跨集命名/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'apply-suggestion' }));

  await waitFor(() => {
    expect(handler).toHaveBeenCalledTimes(1);
  });
  const event = handler.mock.calls[0]?.[0] as CustomEvent<{ projectId: string }>;
  expect(event.detail).toMatchObject({ projectId: 'p1' });

  window.removeEventListener(SPEAKER_MAPPING_CHANGED_EVENT, handler);
});
