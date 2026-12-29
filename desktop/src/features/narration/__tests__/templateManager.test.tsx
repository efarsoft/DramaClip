// @vitest-environment jsdom
/** 变体向导（0.2.9 C 批）：新建/编辑的真实点击路径——只提交改过的卡、一条没改不可
 *  保存、编辑时基础模式锁定、清空=回到出厂文本。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModeTemplateView, TemplateBaseInfo } from '@dramaclip/protocol';
import { useModeMetaStore } from '../../../components/modeMeta';
import { TemplateEditorModal } from '../TemplateManager';

const api = vi.hoisted(() => ({
  list: vi.fn<() => Promise<unknown>>(),
  create: vi.fn<(params: unknown) => Promise<{ ok: boolean; mode: string }>>(),
  update: vi.fn<(params: unknown) => Promise<{ ok: boolean }>>(),
  archive: vi.fn<(params: unknown) => Promise<{ ok: boolean }>>(),
  apply: vi.fn<(mode: string) => Promise<{ ok: boolean; applied: string[] }>>(),
  resetGlobal: vi.fn<() => Promise<{ ok: boolean; restored: string[] }>>(),
  validateTemplate: vi.fn<(params: unknown) => Promise<{ ok: boolean; problems: string[]; template: unknown; diff: Record<string, unknown> }>>(),
  listPresets: vi.fn<() => Promise<unknown[]>>(),
  listStyles: vi.fn<() => Promise<unknown[]>>(),
}));

vi.mock('../../../services/client', () => ({
  modesApi: { list: () => api.list() },
  modesTemplateApi: {
    create: (params: unknown) => api.create(params),
    update: (params: unknown) => api.update(params),
    archive: (params: unknown) => api.archive(params),
    apply: (mode: string) => api.apply(mode),
    resetGlobal: () => api.resetGlobal(),
    validateTemplate: (params: unknown) => api.validateTemplate(params),
  },
  subtitleApi: { listPresets: () => api.listPresets() },
  narrationApi: { listStyles: () => api.listStyles() },
}));

const BASE: TemplateBaseInfo = {
  mode: 'intro_narration',
  brief_keys: ['brief.intro_hook', 'brief.cta_intro'],
  brief_defaults: { 'brief.intro_hook': '出厂钩子', 'brief.cta_intro': '出厂收尾' },
  brief_titles: { 'brief.intro_hook': '片头钩子', 'brief.cta_intro': '片头解说·收尾' },
};

const EXISTING: ModeTemplateView = {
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

function Harness({
  target,
  copyFrom = null,
}: {
  target: ModeTemplateView | null;
  copyFrom?: ModeTemplateView | null;
}): React.ReactElement {
  return (
    <AntdApp>
      <TemplateEditorModal target={target} copyFrom={copyFrom} onClose={() => undefined} />
    </AntdApp>
  );
}

/** antd 给两字按钮自动插空格（「建 卡」），匹配时放行空白。 */
function buildButton(): HTMLButtonElement {
  return screen.getByRole('button', { name: /建\s*卡|保\s*存/ });
}

async function pickBase(label: string): Promise<void> {
  const combobox = screen.getByLabelText('基础模式');
  fireEvent.mouseDown(combobox.parentElement ?? combobox);
  const option = await screen.findByText(label, { selector: '.ant-select-item-option-content' });
  fireEvent.click(option);
}

/** 保存后刷新合并视图的回包：基础模式清单原样回，清场判据看 cards（初始 null）。 */
const REFRESHED = { modes: [], templates: [], template_bases: [BASE] };

/** 刷新落定再收场：别把上一条的异步尾巴甩给下一条（清空它的基础模式清单）。 */
async function settled(): Promise<void> {
  await waitFor(() => {
    expect(useModeMetaStore.getState().cards).toEqual([]);
  });
}

class NoResizeObserver {
  observe(): void {
    // 尺寸观察交给真浏览器（TextArea autoSize 用到）
  }

  unobserve(): void {
    // 同上
  }

  disconnect(): void {
    // 同上
  }
}

beforeEach(() => {
  globalThis.ResizeObserver = NoResizeObserver;
  api.listPresets.mockResolvedValue([]);
  api.listStyles.mockResolvedValue([]);
  useModeMetaStore.setState({ cards: null, templates: [], templateBases: [BASE], settled: true });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('TemplateEditorModal', () => {
  it('新建：没选基础模式不可建卡；选了之后每张卡都是出厂文本，一条不改仍不可建卡', async () => {
    render(<Harness target={null} />);
    expect(buildButton().disabled).toBe(true);
    expect(screen.getByText('先选一个基础模式')).toBeTruthy();

    await pickBase('片头解说');
    expect(screen.getByText('片头钩子')).toBeTruthy();
    expect(screen.getByText('片头解说·收尾')).toBeTruthy();
    expect(screen.getAllByText('出厂').length).toBe(2);
    expect(screen.getByDisplayValue('出厂钩子')).toBeTruthy();

    fireEvent.change(screen.getByLabelText('模板名字'), { target: { value: '片头·悬念加强版' } });
    expect(buildButton().disabled).toBe(true);
    expect(screen.getByText(/至少改一条槽位文案/)).toBeTruthy();
  });

  it('新建：改一条槽位文案后建卡，只提交改过的那张卡', async () => {
    api.create.mockResolvedValue({ ok: true, mode: 't_ffffffff' });
    api.list.mockResolvedValue(REFRESHED);
    render(<Harness target={null} />);
    await pickBase('片头解说');
    fireEvent.change(screen.getByLabelText('模板名字'), { target: { value: '片头·悬念加强版' } });
    fireEvent.change(screen.getByLabelText('模板副标题'), { target: { value: '钩子更狠' } });
    fireEvent.change(screen.getByLabelText('片头钩子槽位文案'), {
      target: { value: '第一句必须是悬念问句' },
    });
    expect(screen.getAllByText('已改').length).toBe(1);
    expect(screen.getByText('已改 1 项（文案 / 参数 / 策略 / 质量）')).toBeTruthy();

    fireEvent.click(buildButton());
    await waitFor(() => {
      expect(api.create).toHaveBeenCalledTimes(1);
    });
    expect(api.create).toHaveBeenCalledWith({
      base: 'intro_narration',
      label: '片头·悬念加强版',
      desc: '钩子更狠',
      briefs: { 'brief.intro_hook': '第一句必须是悬念问句' },
      params: {},
      promo_tasks: [],
    });
    await settled();
  });

  it('把改过的卡清空=回到出厂文本，不再算覆盖', async () => {
    render(<Harness target={null} />);
    await pickBase('片头解说');
    fireEvent.change(screen.getByLabelText('模板名字'), { target: { value: '甲' } });
    const hook = screen.getByLabelText('片头钩子槽位文案');
    fireEvent.change(hook, { target: { value: '改成别的' } });
    expect(buildButton().disabled).toBe(false);
    fireEvent.change(hook, { target: { value: '   ' } });
    expect(buildButton().disabled).toBe(true);
  });

  it('复制已有模板：作为新建草稿打开，名字带副本，保存走 create 并保留原覆盖', async () => {
    api.create.mockResolvedValue({ ok: true, mode: 't_ffffffff' });
    api.list.mockResolvedValue(REFRESHED);
    render(<Harness target={null} copyFrom={EXISTING} />);
    expect(screen.getByDisplayValue('片头·悬念加强版·副本')).toBeTruthy();
    expect(screen.getByDisplayValue('第一句必须是悬念问句')).toBeTruthy();
    fireEvent.click(buildButton());
    await waitFor(() => {
      expect(api.create).toHaveBeenCalledTimes(1);
    });
    expect(api.create).toHaveBeenCalledWith({
      base: 'intro_narration',
      label: '片头·悬念加强版·副本',
      desc: '钩子更狠',
      briefs: { 'brief.intro_hook': '第一句必须是悬念问句' },
      params: {},
      promo_tasks: [],
    });
    await settled();
  });

  it('编辑：基础模式锁定、现值带「已改」、保存走 update 并刷新', async () => {
    api.update.mockResolvedValue({ ok: true });
    api.list.mockResolvedValue(REFRESHED);
    render(<Harness target={EXISTING} />);
    expect(screen.getByLabelText('基础模式')).toHaveProperty('disabled', true);
    expect(screen.getByDisplayValue('第一句必须是悬念问句')).toBeTruthy();
    expect(screen.getAllByText('已改').length).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: '恢复出厂文本' }));
    expect(screen.getByDisplayValue('出厂钩子')).toBeTruthy();
    expect(buildButton().disabled).toBe(true);

    fireEvent.change(screen.getByLabelText('片头解说·收尾槽位文案'), { target: { value: '只留缺口' } });
    fireEvent.change(screen.getByLabelText('模板名字'), { target: { value: '片头·收尾改短' } });
    fireEvent.click(buildButton());
    await waitFor(() => {
      expect(api.update).toHaveBeenCalledTimes(1);
    });
    expect(api.update).toHaveBeenCalledWith({
      mode: 't_0a1b2c3d',
      label: '片头·收尾改短',
      desc: '钩子更狠',
      briefs: { 'brief.cta_intro': '只留缺口' },
      params: {},
      promo_tasks: [],
    });
    await settled();
  });
});


describe('TemplateEditorModal 干跑校验', () => {
  it('点校验预览调用 validateTemplate，通过后显示可保存', async () => {
    api.validateTemplate.mockResolvedValue({ ok: true, problems: [], template: {}, diff: {} });
    render(<Harness target={EXISTING} />);
    fireEvent.change(screen.getByLabelText('模板名字'), { target: { value: '片头·校验' } });
    fireEvent.click(screen.getByRole('button', { name: /校验预览/ }));
    await waitFor(() => {
      expect(api.validateTemplate).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText('校验通过：可保存')).toBeTruthy();
  });
});
