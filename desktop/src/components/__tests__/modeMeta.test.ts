/** modeMeta：默认表 + 服务端合并视图的读写口（0.2.9 A 批起 label/desc/hidden/order 可配置；
 *  C 批起合并视图含变体卡，store 另存变体清单与可带变体的基础模式）。 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModeCardMeta, ModeTemplateView } from '@dramaclip/protocol';
import {
  MODE_INFO,
  baseModeOf,
  isTemplateMode,
  modeCards,
  modeDesc,
  modeLabel,
  selectableModeCards,
  useModeMetaStore,
} from '../modeMeta';

const api = vi.hoisted(() => ({
  list: vi.fn<() => Promise<unknown>>(),
}));

vi.mock('../../services/client', () => ({
  modesApi: { list: () => api.list() },
}));

const VARIANT: ModeTemplateView = {
  mode: 't_0a1b2c3d',
  base: 'intro_narration',
  label: '片头·悬念加强版',
  desc: '',
  briefs: { 'brief.intro_hook': 'x' },
  params: {},
  promo_tasks: [],
  brief_defaults: { 'brief.intro_hook': '出厂' },
  archived: false,
};

function card(extra: Partial<ModeCardMeta> & { mode: string }): ModeCardMeta {
  return {
    label: extra.mode,
    desc: '',
    needs: ['copy', 'voice'],
    task_scoped: true,
    hidden: false,
    order: 0,
    overridden: false,
    params: {},
    promo_tasks: [],
    template_of: null,
    ...extra,
  };
}

beforeEach(() => {
  // 回兜底态：每条用例自己决定要不要塞合并视图
  useModeMetaStore.setState({ cards: null, templates: [], templateBases: [], settled: false });
});

describe('默认表（静态兜底）', () => {
  it('九种可供应模式都有中文名（模式九宫格的可选面就是这张表）', () => {
    expect(MODE_INFO).toHaveLength(9);
    expect(MODE_INFO.every((item) => item.label !== '' && item.desc !== '')).toBe(true);
    expect(modeLabel('dialogue_narration')).toBe('剧情解说');
  });

  it('已完全移除的模式不在可选面，原样显示 id（高光混剪 2026-11-12 清除）', () => {
    expect(MODE_INFO.some((item) => item.mode === 'highlight_cut')).toBe(false);
    expect(modeLabel('highlight_cut')).toBe('highlight_cut');
  });

  it('未知模式原样显示、没有模式统称成片（宁可露 id 不给空白）', () => {
    expect(modeLabel('mystery_mode')).toBe('mystery_mode');
    expect(modeLabel(undefined)).toBe('成片');
  });

  it('兜底视图与服务端默认同构：九卡、无隐藏、order=内置序', () => {
    const cards = modeCards();
    expect(cards).toHaveLength(9);
    expect(cards.every((item) => !item.hidden && !item.overridden)).toBe(true);
    expect(cards.map((item) => item.mode)).toEqual(MODE_INFO.map((item) => item.mode));
  });
});

describe('合并视图（服务端覆盖已套用）', () => {
  it('modeLabel 跟合并视图走：改名后卡片、方案卡、作品标签读同一个名字', () => {
    useModeMetaStore.setState({
      cards: [
        card({ mode: 'raw_clip', label: '纯原片剪辑', needs: [], order: 0 }),
        card({ mode: 'intro_narration', label: '开场炸点', order: 1 }),
      ],
      settled: true,
    });
    expect(modeLabel('intro_narration')).toBe('开场炸点');
    expect(modeDesc('intro_narration')).toBe('');
  });

  it('合并视图是完整清单：服务端把默认也一起给（改名只落在被覆盖的卡上）', () => {
    useModeMetaStore.setState({
      cards: [
        card({ mode: 'raw_clip', label: '纯原片剪辑', needs: [], order: 0 }),
        card({ mode: 'dialogue_narration', label: '剧情解说', order: 1 }),
      ],
      settled: true,
    });
    expect(modeLabel('dialogue_narration')).toBe('剧情解说');
    expect(modeLabel('raw_clip')).toBe('纯原片剪辑');
  });

  it('selectableModeCards 剔除软下架；modeCards 保留（历史方案要靠它渲染）', () => {
    useModeMetaStore.setState({
      cards: [
        card({ mode: 'raw_clip', label: '纯原片剪辑', needs: [], order: 0 }),
        card({ mode: 'intro_narration', label: '片头解说', hidden: true, order: 1 }),
      ],
      settled: true,
    });
    expect(selectableModeCards().map((item) => item.mode)).toEqual(['raw_clip']);
    expect(modeCards()).toHaveLength(2);
  });

  it('展示序=服务端给的清单序（order 由服务端排好，前端不再排第二遍）', () => {
    useModeMetaStore.setState({
      cards: [
        card({ mode: 'intro_narration', label: '片头解说', order: 0 }),
        card({ mode: 'raw_clip', label: '纯原片剪辑', needs: [], order: 1 }),
      ],
      settled: true,
    });
    expect(modeCards().map((item) => item.mode)).toEqual(['intro_narration', 'raw_clip']);
  });
});

describe('变体卡（C 批：合并视图里紧跟基础卡）', () => {
  it('变体按卡片 id 取名；已归档的变体不可选但名字仍解析得出（历史方案靠它）', () => {
    useModeMetaStore.setState({
      cards: [
        card({ mode: 'intro_narration', label: '片头解说', order: 1 }),
        card({ mode: 't_0a1b2c3d', label: '片头·悬念加强版', order: 1, template_of: 'intro_narration' }),
        card({ mode: 't_ffffffff', label: '片头·旧试验', order: 1, template_of: 'intro_narration', hidden: true }),
      ],
      settled: true,
    });
    expect(modeLabel('t_0a1b2c3d')).toBe('片头·悬念加强版');
    expect(modeLabel('t_ffffffff')).toBe('片头·旧试验');
    expect(selectableModeCards().map((item) => item.mode)).toEqual(['intro_narration', 't_0a1b2c3d']);
  });

  it('baseModeOf 把变体归到基础模式；内置卡与未知 id 原样返回', () => {
    useModeMetaStore.setState({
      cards: [card({ mode: 't_0a1b2c3d', label: 'x', template_of: 'intro_narration' })],
      settled: true,
    });
    expect(baseModeOf('t_0a1b2c3d')).toBe('intro_narration');
    expect(baseModeOf('full_narration')).toBe('full_narration');
    expect(baseModeOf('nope')).toBe('nope');
  });

  it('isTemplateMode 只认服务端发号的形状', () => {
    expect(isTemplateMode('t_0a1b2c3d')).toBe(true);
    expect(isTemplateMode('v_ABCDEFGH')).toBe(false);
    expect(isTemplateMode('intro_narration')).toBe(false);
    expect(isTemplateMode(undefined)).toBe(false);
  });

  it('refresh 把变体清单与可带变体的基础模式一起收进 store', async () => {
    const bases = {
      mode: 'intro_narration',
      brief_keys: ['brief.intro_hook'],
      brief_defaults: { 'brief.intro_hook': '出厂' },
      brief_titles: { 'brief.intro_hook': '片头钩子' },
    };
    api.list.mockResolvedValue({ modes: [], templates: [VARIANT], template_bases: [bases] });
    await useModeMetaStore.getState().refresh();
    expect(useModeMetaStore.getState().templates).toEqual([VARIANT]);
    expect(useModeMetaStore.getState().templateBases).toEqual([bases]);
    // 空变体表：两段仍是协议必填字段，store 不收 undefined
    api.list.mockResolvedValue({ modes: [], templates: [], template_bases: [] });
    await useModeMetaStore.getState().refresh();
    expect(useModeMetaStore.getState().templates).toEqual([]);
    expect(useModeMetaStore.getState().templateBases).toEqual([]);
  });
});
