// @vitest-environment jsdom
/**
 * 转写卡说话人显示（v0.2.5 2.1）：分离链在库而界面零渲染——带 speaker 的段行前缀
 * 出「角色X」Chip；无标签不占位；同一角色恒定同色（看得出谁在说）。
 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { AsrSegment } from '@dramaclip/protocol';
import { TranscriptCard } from '../TranscriptCard';

afterEach(cleanup);

function renderCard(segments: AsrSegment[]) {
  render(
    <TranscriptCard
      segments={segments}
      resyncing={false}
      refining={false}
      onSeek={vi.fn()}
      onSaveEdit={vi.fn()}
      onResync={vi.fn()}
      onRefine={vi.fn()}
    />,
  );
}

function chipOf(text: string): HTMLElement {
  const chips = screen.getAllByText(text);
  expect(chips.length).toBeGreaterThan(0);
  const chip = chips.at(0);
  if (chip === undefined) throw new Error('测试前置失败：未找到 Chip');
  expect(chip.tagName).toBe('SPAN');
  return chip;
}

it('带 speaker 的段行前缀出角色 Chip', () => {
  renderCard([{ start: 0, end: 2, text: '原句', speaker: '角色A' }]);
  expect(screen.getByText('角色A')).toBeTruthy();
});

it('无 speaker 不占位（纯 ASR/塌缩降级后的行保持原样）', () => {
  renderCard([{ start: 0, end: 2, text: '原句' }]);
  expect(screen.queryByText('角色A')).toBeNull();
});

it('同一角色恒定同色，不同角色颜色不同', () => {
  renderCard([
    { start: 0, end: 2, text: '甲说', speaker: '角色A' },
    { start: 2, end: 4, text: '甲再说', speaker: '角色A' },
    { start: 4, end: 6, text: '乙说', speaker: '角色B' },
  ]);
  const first = chipOf('角色A');
  const repeat = chipOf('角色A');
  const other = chipOf('角色B');
  expect(first.style.color).toBe(repeat.style.color);
  expect(first.style.color).not.toBe(other.style.color);
});

it('真名映射后 Chip 显示真名，颜色仍按原标签稳定（2.2）', () => {
  render(
    <TranscriptCard
      segments={[
        { start: 0, end: 2, text: '甲说', speaker: '角色A' },
        { start: 2, end: 4, text: '乙说', speaker: '角色B' },
      ]}
      resyncing={false}
      refining={false}
      onSeek={vi.fn()}
      onSaveEdit={vi.fn()}
      onResync={vi.fn()}
      onRefine={vi.fn()}
      speakerMapping={{ 角色A: '汪言' }}
    />,
  );
  expect(screen.getByText('汪言')).toBeTruthy();
  expect(screen.queryByText('角色A')).toBeNull();
  const mapped = screen.getByText('汪言');
  const unmapped = screen.getByText('角色B');
  expect(mapped.style.color).not.toBe(unmapped.style.color);
});

// 角色号是集内编号：同一部剧第 1 集的角色A 和第 9 集的角色A 不是同一个人。
// 自动识别人物写的键带集号，Chip 必须按集查，否则名字会套到别人身上。
it('带集号的映射优先于裸标签（同一标签不同集可以是两个人）', () => {
  render(
    <TranscriptCard
      segments={[{ start: 0, end: 2, text: '甲说', speaker: '角色A' }]}
      resyncing={false}
      refining={false}
      onSeek={vi.fn()}
      onSaveEdit={vi.fn()}
      onResync={vi.fn()}
      onRefine={vi.fn()}
      speakerMapping={{ 角色A: '旧人工名', '9|角色A': '石头' }}
      episodeNumber={9}
    />,
  );
  expect(screen.getByText('石头')).toBeTruthy();
  expect(screen.queryByText('旧人工名')).toBeNull();
});

it('本集没有带集号的键时回落到裸标签（兼容老的人工映射）', () => {
  render(
    <TranscriptCard
      segments={[{ start: 0, end: 2, text: '甲说', speaker: '角色A' }]}
      resyncing={false}
      refining={false}
      onSeek={vi.fn()}
      onSaveEdit={vi.fn()}
      onResync={vi.fn()}
      onRefine={vi.fn()}
      speakerMapping={{ 角色A: '旧人工名', '9|角色A': '石头' }}
      episodeNumber={1}
    />,
  );
  expect(screen.getByText('旧人工名')).toBeTruthy();
});
