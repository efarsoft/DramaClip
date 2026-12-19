/** 模式卡管理纯逻辑：草稿行、排序移动、保存差量（0.2.9 A 批）。 */
import { describe, expect, it } from 'vitest';
import type { ModeCardMeta } from '@dramaclip/protocol';
import { allLabelsValid, changedPatches, draftRows, moveRow } from '../modeManage';

function card(mode: string, extra: Partial<ModeCardMeta> = {}): ModeCardMeta {
  return {
    label: mode,
    desc: '',
    needs: ['copy', 'voice'],
    task_scoped: true,
    hidden: false,
    order: 0,
    overridden: false,
    params: {},
    promo_tasks: [],
    template_of: null,
    mode,
    ...extra,
  };
}

const SERVER = [
  card('raw_clip', { label: '纯原片剪辑', needs: [], order: 0 }),
  card('intro_narration', { label: '片头解说', order: 1 }),
];

describe('draftRows', () => {
  it('保持服务端展示序，字段照抄', () => {
    const rows = draftRows(SERVER);
    expect(rows.map((row) => row.mode)).toEqual(['raw_clip', 'intro_narration']);
    expect(rows[1]).toMatchObject({ label: '片头解说', hidden: false, overridden: false });
  });
});

describe('moveRow', () => {
  it('上移交换相邻两行', () => {
    const rows = moveRow(draftRows(SERVER), 'intro_narration', -1);
    expect(rows.map((row) => row.mode)).toEqual(['intro_narration', 'raw_clip']);
  });

  it('首行上移、末行下移都原样返回（越界不产生副作用）', () => {
    const rows = draftRows(SERVER);
    expect(moveRow(rows, 'raw_clip', -1)).toEqual(rows);
    expect(moveRow(rows, 'intro_narration', 1)).toEqual(rows);
  });
});

describe('changedPatches', () => {
  it('只带真正改了的字段', () => {
    const rows = draftRows(SERVER).map((row) =>
      row.mode === 'intro_narration' ? { ...row, label: '开场炸点', hidden: true } : row,
    );
    expect(changedPatches(SERVER, rows)).toEqual([
      { mode: 'intro_narration', label: '开场炸点', hidden: true },
    ]);
  });

  it('重排后每张换了位置的卡都带 order（按行序出补丁）', () => {
    const rows = moveRow(draftRows(SERVER), 'intro_narration', -1);
    expect(changedPatches(SERVER, rows)).toEqual([
      { mode: 'intro_narration', order: 0 },
      { mode: 'raw_clip', order: 1 },
    ]);
  });

  it('没动就不出补丁（保存钮因此可判空转）', () => {
    expect(changedPatches(SERVER, draftRows(SERVER))).toEqual([]);
  });

  it('内置卡改了出片参数才进补丁（与自定义模板行为对称）', () => {
    const rows = draftRows(SERVER).map((row) =>
      row.mode === 'intro_narration' ? { ...row, params: { 'export.bgm': 'false' } } : row,
    );
    expect(changedPatches(SERVER, rows)).toEqual([
      { mode: 'intro_narration', params: { 'export.bgm': 'false' } },
    ]);
  });

  it('draftRows 带出服务端已绑的 params', () => {
    const withP = [card('intro_narration', { params: { 'narration.variants_per_mode': '5' } })];
    expect(draftRows(withP)[0]?.params).toEqual({ 'narration.variants_per_mode': '5' });
  });

  it('稀疏 order 是合法展示值，不编辑时不该被归一成补丁', () => {
    const sparse = [
      card('raw_clip', { label: '纯原片剪辑', needs: [], order: 9 }),
      card('intro_narration', { label: '片头解说', order: 12 }),
    ];
    expect(changedPatches(sparse, draftRows(sparse))).toEqual([]);
  });
});

describe('allLabelsValid', () => {
  it('空名字拦保存（卡片没名字=网格里出现一张空白卡）', () => {
    const rows = draftRows(SERVER).map((row) => ({ ...row, label: '  ' }));
    expect(allLabelsValid(rows)).toBe(false);
    expect(allLabelsValid(draftRows(SERVER))).toBe(true);
  });
});
