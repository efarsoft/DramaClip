// @vitest-environment jsdom
/**
 * 批量改名弹窗（0.2.8 F 线）：先勾名字 → 看影响 → 应用；没看影响之前「应用」不可点。
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { SpeakerRenameModal } from '../SpeakerRenameModal';

const {
  speakerAliasTable,
  speakerRenamePreview,
  speakerRenameApply,
} = vi.hoisted(() => ({
  speakerAliasTable: vi.fn(),
  speakerRenamePreview: vi.fn(),
  speakerRenameApply: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  analysisApi: { speakerAliasTable, speakerRenamePreview, speakerRenameApply },
}));

const INVENTORY = [
  { label: '角色A', episodes: [1, 3], sentences: 12, current_names: [] },
  { label: '角色B', episodes: [3], sentences: 4, current_names: ['旧名'] },
];

const PLACEHOLDER = '全剧通行名字（留空=先不改）';

afterEach(() => {
  cleanup();
  speakerAliasTable.mockReset();
  speakerRenamePreview.mockReset();
  speakerRenameApply.mockReset();
});

function renderModal() {
  const onApplied = vi.fn();
  const onClose = vi.fn();
  speakerAliasTable.mockResolvedValue({ aliases: {}, inventory: INVENTORY });
  render(
    <AntdApp>
      <SpeakerRenameModal open projectId="p1" onClose={onClose} onApplied={onApplied} />
    </AntdApp>,
  );
  return { onApplied, onClose };
}

/** 逐行输入框：取第 index 个，越界就抛（比 `!` 诚实）。 */
function nameInputAt(index: number): HTMLElement {
  const inputs = screen.getAllByPlaceholderText(PLACEHOLDER);
  const input = inputs[index];
  if (input === undefined) throw new Error(`没有第 ${String(index)} 个输入框`);
  return input;
}

function typeName(index: number, value: string): void {
  fireEvent.change(nameInputAt(index), { target: { value } });
}

it('打开就列出全剧标签与它覆盖的集数', async () => {
  renderModal();
  await screen.findByText('角色A');
  expect(screen.getByText('角色B')).toBeTruthy();
  expect(screen.getByText(/第 1、3 集 · 12 句/)).toBeTruthy();
  expect(screen.getByText(/现在叫「旧名」/)).toBeTruthy();
});

it('没看影响之前「应用」不可点', async () => {
  renderModal();
  await screen.findByText('角色A');
  expect(screen.getByRole('button', { name: '应 用' }).hasAttribute('disabled')).toBe(true);
});

it('看影响之后显示总句数与告警，应用成功才回调', async () => {
  const { onApplied, onClose } = renderModal();
  await screen.findByText('角色A');
  typeName(0, '林晚');
  speakerRenamePreview.mockResolvedValue({
    rows: [{ alias: '角色A', name: '林晚', episodes: [1, 3], sentences: 12, overrides: 0 }],
    total_sentences: 12,
    warnings: ['同一集里两个人会叫同一个名字'],
    inventory: INVENTORY,
  });
  fireEvent.click(screen.getByRole('button', { name: '看影响' }));
  expect(await screen.findByText(/12 句的称呼会变/)).toBeTruthy();
  expect(screen.getByText('同一集里两个人会叫同一个名字')).toBeTruthy();

  speakerRenameApply.mockResolvedValue({ ok: true, keys: 2, episodes: [1, 3], names: {} });
  const applyButton = screen.getByRole('button', { name: '应 用' });
  expect(applyButton.hasAttribute('disabled')).toBe(false);
  fireEvent.click(applyButton);
  await waitFor(() => {
    expect(speakerRenameApply).toHaveBeenCalledWith('p1', { 角色A: '林晚' });
  });
  expect(onApplied).toHaveBeenCalled();
  expect(onClose).toHaveBeenCalled();
});

it('一条都没命中时应用保持不可点（服务端会报错，别让人白点）', async () => {
  renderModal();
  await screen.findByText('角色A');
  typeName(0, '林晚');
  speakerRenamePreview.mockResolvedValue({
    rows: [{ alias: '角色A', name: '林晚', episodes: [], sentences: 0, overrides: 0 }],
    total_sentences: 0,
    warnings: ['「角色A」在所有已分析集里都没出现，这条不会生效'],
    inventory: INVENTORY,
  });
  fireEvent.click(screen.getByRole('button', { name: '看影响' }));
  await screen.findByText(/都没出现/);
  expect(screen.getByRole('button', { name: '应 用' }).hasAttribute('disabled')).toBe(true);
});

it('存草稿只写术语表，不触发应用', async () => {
  renderModal();
  await screen.findByText('角色A');
  typeName(0, '林晚');
  fireEvent.click(screen.getByRole('button', { name: '存草稿' }));
  await waitFor(() => {
    expect(speakerAliasTable).toHaveBeenCalledWith('p1', { 角色A: '林晚' });
  });
  expect(speakerRenameApply).not.toHaveBeenCalled();
});
