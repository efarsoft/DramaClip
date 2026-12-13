/**
 * 批量改名视图函数（0.2.8 F 线）：空草稿不算改名、同一名字不重复提交、
 * 一集都没命中时不许点应用。
 */
import { describe, expect, it } from 'vitest';
import { canApply, changesOf, reachText, rowsOf, summaryText } from '../renameView';
import type { SpeakerAliasEntry, SpeakerRenamePreview } from '@dramaclip/protocol';

const inventory: SpeakerAliasEntry[] = [
  { label: '角色A', episodes: [1, 3], sentences: 12, current_names: [] },
  { label: '角色B', episodes: [3], sentences: 4, current_names: ['旧名'] },
];

describe('rowsOf', () => {
  it('草稿优先用已存术语表，没有就沿用现有称呼', () => {
    const rows = rowsOf(inventory, { 角色A: '林晚' });
    expect(rows[0]).toMatchObject({ label: '角色A', draft: '林晚', current: '' });
    expect(rows[1]).toMatchObject({ label: '角色B', draft: '旧名', current: '旧名' });
  });
});

describe('changesOf', () => {
  it('空草稿不算改名，与现有称呼相同的也不算', () => {
    const rows = rowsOf(inventory, {});
    const changed = rows.map((row) =>
      row.label === '角色A' ? { ...row, draft: '林晚' } : { ...row, draft: '   ' },
    );
    expect(changesOf(changed)).toEqual({ 角色A: '林晚' });
  });

  it('去掉首尾空白再比较，避免多一个空格就被当成改名', () => {
    const rows = rowsOf(inventory, {});
    const second = rows[1];
    if (second === undefined) throw new Error('清单少了一行');
    expect(changesOf([{ ...second, draft: ' 旧名 ' }])).toEqual({});
  });
});

describe('reachText', () => {
  it('说清哪几集几句；一集都没有时不说 0 集', () => {
    expect(reachText({ episodes: [1, 3], sentences: 12 })).toBe('第 1、3 集 · 12 句');
    expect(reachText({ episodes: [], sentences: 0 })).toContain('都没出现');
  });
});

describe('summaryText', () => {
  it('报总句数与覆盖集数，并明说原文不动', () => {
    const preview: SpeakerRenamePreview = {
      rows: [
        { alias: '角色A', name: '林晚', episodes: [1], sentences: 8, overrides: 0 },
        { alias: '角色B', name: '石头', episodes: [2], sentences: 6, overrides: 2 },
      ],
      total_sentences: 14,
      warnings: [],
      inventory,
    };
    const text = summaryText(preview);
    expect(text).toContain('14 句');
    expect(text).toContain('2 集');
    expect(text).toContain('一个字都不动');
  });
});

describe('canApply', () => {
  it('没有预览或一条都没命中都不许应用', () => {
    expect(canApply(null)).toBe(false);
    expect(
      canApply({
        rows: [{ alias: '角色Z', name: '林晚', episodes: [], sentences: 0, overrides: 0 }],
        total_sentences: 0,
        warnings: [],
        inventory: [],
      }),
    ).toBe(false);
    expect(
      canApply({
        rows: [{ alias: '角色A', name: '林晚', episodes: [1], sentences: 3, overrides: 0 }],
        total_sentences: 3,
        warnings: [],
        inventory: [],
      }),
    ).toBe(true);
  });
});
