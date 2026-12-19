// @vitest-environment jsdom
/** 模式卡管理弹窗：行渲染、保存发真 RPC、恢复默认走 reset（0.2.9 A 批）；
 *  变体卡不进内置行、变体清单挂在下半区（C 批）。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModeCardMeta, ModesMetaListResult, ModeTemplateView, TemplateBaseInfo } from '@dramaclip/protocol';
import { useModeMetaStore } from '../../../components/modeMeta';
import { ModeManageModal } from '../ModeManageModal';

const api = vi.hoisted(() => ({
  list: vi.fn<() => Promise<ModesMetaListResult>>(),
  update: vi.fn<(patch: unknown) => Promise<{ ok: boolean }>>(),
  reset: vi.fn<(mode: string) => Promise<{ ok: boolean }>>(),
  create: vi.fn<(params: unknown) => Promise<{ ok: boolean; mode: string }>>(),
  archive: vi.fn<(params: unknown) => Promise<{ ok: boolean }>>(),
}));

vi.mock('../../../services/client', () => ({
  modesApi: {
    list: () => api.list(),
    update: (patch: unknown) => api.update(patch),
    reset: (mode: string) => api.reset(mode),
  },
  modesTemplateApi: {
    create: (params: unknown) => api.create(params),
    update: (params: unknown) => api.update(params),
    archive: (params: unknown) => api.archive(params),
  },
}));

function card(mode: string, label: string, extra: Partial<ModeCardMeta> = {}): ModeCardMeta {
  return {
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
    mode,
    label,
  };
}

const RAW_CARD = card('raw_clip', '纯原片剪辑', { needs: [], order: 0 });
const INTRO_CARD = card('intro_narration', '片头解说', { order: 1, overridden: true });
const SERVER_CARDS = [RAW_CARD, INTRO_CARD];

const BASE: TemplateBaseInfo = {
  mode: 'intro_narration',
  brief_keys: ['brief.intro_hook', 'brief.cta_intro'],
  brief_defaults: { 'brief.intro_hook': '出厂钩子', 'brief.cta_intro': '出厂收尾' },
  brief_titles: { 'brief.intro_hook': '片头钩子', 'brief.cta_intro': '片头解说·收尾' },
};

const VARIANT: ModeTemplateView = {
  mode: 't_0a1b2c3d',
  base: 'intro_narration',
  label: '片头·悬念加强版',
  desc: '钩子更狠',
  briefs: { 'brief.intro_hook': '第一句必须是悬念问句' },
  params: {},
  promo_tasks: [],
  brief_defaults: BASE.brief_defaults,
  archived: false,
};

const WITH_VARIANT = [
  RAW_CARD,
  INTRO_CARD,
  card('t_0a1b2c3d', '片头·悬念加强版', { order: 1, overridden: true, template_of: 'intro_narration' }),
  card('cross_narration', '交叉解说', { order: 2 }),
];

function Harness(): React.ReactElement {
  return (
    <AntdApp>
      <ModeManageModal open onClose={() => undefined} />
    </AntdApp>
  );
}

beforeEach(() => {
  useModeMetaStore.setState({ cards: SERVER_CARDS, templates: [], templateBases: [], settled: true });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ModeManageModal', () => {
  it('渲染全部卡与「已改」标记', () => {
    render(<Harness />);
    expect(screen.getByDisplayValue('纯原片剪辑')).toBeTruthy();
    expect(screen.getByDisplayValue('片头解说')).toBeTruthy();
    expect(screen.getAllByText('已改').length).toBe(1);
  });

  it('变体卡不进内置行：只在内置卡里排序，位次不被变体顶偏', async () => {
    api.update.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue({ modes: WITH_VARIANT, templates: [VARIANT], template_bases: [BASE] });
    useModeMetaStore.setState({
      cards: WITH_VARIANT,
      templates: [VARIANT],
      templateBases: [BASE],
    });
    render(<Harness />);
    // 变体的名字只是清单里的一行文字，不是可编辑的内置卡输入框
    expect(screen.getByText('片头·悬念加强版')).toBeTruthy();
    expect(screen.queryByDisplayValue('片头·悬念加强版')).toBeNull();
    expect(screen.getByText(/基于：片头解说 · 改了 1 条槽位文案/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '上移 片头解说' }));
    fireEvent.click(screen.getByRole('button', { name: /保存/ }));
    await waitFor(() => {
      expect(api.update).toHaveBeenCalledTimes(2);
    });
    const patches = api.update.mock.calls.map(([patch]) => patch as { mode: string; order?: number });
    expect(patches).toEqual([
      { mode: 'intro_narration', order: 0 },
      { mode: 'raw_clip', order: 1 },
    ]);
  });

  it('归档走 templates.archive 并刷新合并视图', async () => {
    api.archive.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue({ modes: WITH_VARIANT, templates: [VARIANT], template_bases: [BASE] });
    useModeMetaStore.setState({ cards: WITH_VARIANT, templates: [VARIANT], templateBases: [BASE] });
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: '归档' }));
    await waitFor(() => {
      expect(api.archive).toHaveBeenCalledWith({ mode: 't_0a1b2c3d', archived: true });
    });
    await waitFor(() => {
      expect(api.list).toHaveBeenCalled();
    });
  });

  it('改名后保存只发改动过的卡，并刷新合并视图', async () => {
    api.update.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue({ modes: SERVER_CARDS, templates: [], template_bases: [] });
    render(<Harness />);
    const input = screen.getByDisplayValue('片头解说');
    fireEvent.change(input, { target: { value: '开场炸点' } });
    fireEvent.click(screen.getByRole('button', { name: /保存/ }));
    await waitFor(() => {
      expect(api.update).toHaveBeenCalledTimes(1);
    });
    expect(api.update).toHaveBeenCalledWith({ mode: 'intro_narration', label: '开场炸点' });
    await waitFor(() => {
      expect(api.list).toHaveBeenCalled();
    });
  });

  it('重排后两张卡都发 order', async () => {
    api.update.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue({ modes: SERVER_CARDS, templates: [], template_bases: [] });
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: '上移 片头解说' }));
    fireEvent.click(screen.getByRole('button', { name: /保存/ }));
    await waitFor(() => {
      expect(api.update).toHaveBeenCalledTimes(2);
    });
    expect(api.update).toHaveBeenCalledWith({ mode: 'raw_clip', order: 1 });
    expect(api.update).toHaveBeenCalledWith({ mode: 'intro_narration', order: 0 });
  });

  it('恢复默认发 reset 并回读', async () => {
    api.reset.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue({ modes: SERVER_CARDS, templates: [], template_bases: [] });
    render(<Harness />);
    // 两行都有恢复默认钮，只有带覆盖的「片头解说」可点
    const enabled = screen
      .getAllByRole('button', { name: '恢复默认' })
      .find((button) => !(button as HTMLButtonElement).disabled);
    expect(enabled).toBeDefined();
    if (enabled !== undefined) fireEvent.click(enabled);
    await waitFor(() => {
      expect(api.reset).toHaveBeenCalledWith('intro_narration');
    });
    await waitFor(() => {
      expect(api.list).toHaveBeenCalled();
    });
  });

  it('没改动时保存钮不可点', () => {
    render(<Harness />);
    const save = screen.getByRole('button', { name: /保存/ });
    expect((save as HTMLButtonElement).disabled).toBe(true);
  });
});
