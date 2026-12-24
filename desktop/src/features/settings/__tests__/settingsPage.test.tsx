// @vitest-environment jsdom
/**
 * 设置页 V2 接线：目录类选项异步注入，取不到要说原因并可重试；
 * 搜索过滤、差异保存（含自定义导出目录）与吸底保存栏。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { SettingsPage } from '../SettingsPage';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  listStyles: vi.fn(),
  listPresets: vi.fn(),
  appPaths: vi.fn(),
  storageInfo: vi.fn(),
  toolsUsage: vi.fn(),
  pickFolder: vi.fn(),
  reveal: vi.fn(),
  saveJson: vi.fn(),
  pickJson: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  rpc: (method: string, params?: unknown): unknown => {
    if (method === 'settings.get') return api.get();
    if (method === 'settings.update') return api.update(params);
    return Promise.reject(new Error(`未预期方法 ${method}`));
  },
  narrationApi: { listStyles: (): unknown => api.listStyles() },
  subtitleApi: { listPresets: (): unknown => api.listPresets() },
  appPaths: (): unknown => api.appPaths(),
  storageInfo: (): unknown => api.storageInfo(),
  toolsApi: { usage: (): unknown => api.toolsUsage() },
  pickFolder: (): unknown => api.pickFolder(),
  revealInFolder: (p: string): unknown => api.reveal(p),
  saveJsonFile: (...args: unknown[]): unknown => api.saveJson(...args),
  pickJsonFile: (): unknown => api.pickJson(),
}));

const VALUES: Record<string, string> = {
  'narration.variants_per_mode': '3',
  'narration.style_id': 'auto',
  'subtitle.default_preset': 'conflict-impact',
  'subtitle.burn': '1',
  'export.output_dir': '',
  'desktop.notify_export_done': '1',
};

beforeAll(() => {
  window.matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  });
  class NoObserver {
    observe(): void {
      /* jsdom 不做布局观察 */
    }

    unobserve(): void {
      /* 同上 */
    }

    disconnect(): void {
      /* 同上 */
    }

    takeRecords(): [] {
      return [];
    }
  }
  globalThis.ResizeObserver = NoObserver;
  globalThis.IntersectionObserver = NoObserver as unknown as typeof IntersectionObserver;
});

function page(initialEntry = '/settings') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AntdApp>
        <SettingsPage />
      </AntdApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.appPaths.mockResolvedValue({
    root: 'D:\\data',
    outputs: 'D:\\data\\outputs',
    models: 'D:\\data\\models',
    logs: 'D:\\data\\logs',
    trash: 'D:\\data\\trash',
  });
  api.storageInfo.mockRejectedValue(new Error('no'));
  api.toolsUsage.mockRejectedValue(new Error('no'));
  api.update.mockResolvedValue({ ok: true });
});

afterEach(() => {
  cleanup();
});

it('V2 分区齐备；字幕预设与风格目录取回后按名字显示', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([{ style_id: 'general', name: '通用', directives: '' }]);
  api.listPresets.mockResolvedValue([
    { preset_id: 'conflict-impact', preset_name: '冲突冲击', description: '' },
  ]);
  page();

  for (const title of [
    '出片与声音',
    '文案与解说',
    '素材分析',
    '字幕',
    'Agent 网关',
    '下载加速',
    '性能与硬件',
    '存储与数据目录',
    '常用目录',
  ]) {
    expect((await screen.findAllByText(title)).length, title).toBeGreaterThan(0);
  }
  expect(screen.getByText('每个模式出几条方案 (K)')).toBeTruthy();
  expect(screen.getByText('内封字幕默认预设')).toBeTruthy();
  expect(screen.getByText('烧录生成字幕')).toBeTruthy();
  expect(await screen.findByText('冲突冲击')).toBeTruthy();
  expect(await screen.findAllByText('自动匹配（推荐）')).toBeTruthy();
});

it('烧录字幕开关与服务端 get_bool 同一真值集：存量 1 显示为开', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  page();

  const burnSwitch = await screen.findByRole('switch', { name: '烧录生成字幕' });
  expect(burnSwitch.getAttribute('aria-checked')).toBe('true');
});

it('预设/风格目录取不到：原因留在行内并可重试', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockRejectedValue(new Error('管道断开'));
  api.listPresets.mockRejectedValue(new Error('管道断开'));
  page();

  expect(await screen.findByText('内封字幕默认预设')).toBeTruthy();
  expect(await screen.findByText('预设目录取不到：管道断开')).toBeTruthy();
  expect(await screen.findByText('风格目录取不到：管道断开')).toBeTruthy();
  expect(await screen.findAllByText('自动匹配（推荐）')).toBeTruthy();
});

it('首次 settings.get 失败可重试恢复', async () => {
  api.get.mockRejectedValueOnce(new Error('服务未就绪')).mockResolvedValueOnce(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  page();

  expect(await screen.findByText('服务未就绪')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }));
  expect((await screen.findAllByText('出片与声音')).length).toBeGreaterThan(0);
  expect(api.get).toHaveBeenCalledTimes(2);
});

it('目录重试取回后故障行消失', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockRejectedValue(new Error('管道断开'));
  api.listPresets.mockRejectedValue(new Error('管道断开'));
  page();
  expect(await screen.findByText('预设目录取不到：管道断开')).toBeTruthy();

  api.listStyles.mockResolvedValue([{ style_id: 'general', name: '通用', directives: '' }]);
  api.listPresets.mockResolvedValue([
    { preset_id: 'conflict-impact', preset_name: '冲突冲击', description: '' },
  ]);
  for (const button of screen.getAllByRole('button', { name: /^重\s?试$/ })) {
    fireEvent.click(button);
  }
  expect(await screen.findByText('冲突冲击')).toBeTruthy();
  await waitFor(() => { expect(screen.queryByText(/目录取不到：/)).toBeNull(); });
});

it('搜索过滤：只保留命中分区，无命中给空态', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  page();

  await screen.findAllByText('出片与声音');
  const search = screen.getByLabelText('搜索设置项');
  fireEvent.change(search, { target: { value: '响度' } });

  // 出片区命中，字幕等不命中的分区标题消失（锚点+标题都不渲染）
  expect(screen.getAllByText('成片响度目标 (LUFS)').length).toBeGreaterThan(0);
  expect(screen.queryByText('烧录生成字幕')).toBeNull();

  fireEvent.change(search, { target: { value: '不存在的关键词xyz' } });
  expect(await screen.findByText(/没有匹配/)).toBeTruthy();
});

it('切换开关后吸底栏出现，保存修改只提交差异键（含通知键）', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  page();

  const notify = await screen.findByRole('switch', { name: '导出完成系统通知' });
  expect(notify.getAttribute('aria-checked')).toBe('true');
  fireEvent.click(notify);

  const save = await screen.findByRole('button', { name: '保存修改' });
  expect(screen.getByText(/已修改 1 项/)).toBeTruthy();
  fireEvent.click(save);

  await waitFor(() => { expect(api.update).toHaveBeenCalledTimes(1); });
  const params = api.update.mock.calls[0]?.[0] as { values: Record<string, string> };
  expect(params.values).toEqual({ 'desktop.notify_export_done': 'false' });
});

it('自定义导出目录：选择目录后进入差异，保存提交 export.output_dir', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  api.pickFolder.mockResolvedValue('D:\\Renders');
  page();

  const choose = await screen.findByRole('button', { name: '选择目录…' });
  fireEvent.click(choose);
  expect(await screen.findByText('D:\\Renders')).toBeTruthy();

  const save = await screen.findByRole('button', { name: '保存修改' });
  fireEvent.click(save);
  await waitFor(() => { expect(api.update).toHaveBeenCalledTimes(1); });
  const params = api.update.mock.calls[0]?.[0] as { values: Record<string, string> };
  expect(params.values['export.output_dir']).toBe('D:\\Renders');
});

it('无人值守总闸默认关，开启后展开预算项并只提交该差异键', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  page();

  const enabled = await screen.findByRole('switch', { name: '导入新剧后自动出片' });
  expect(enabled.getAttribute('aria-checked')).toBe('false');
  expect(screen.queryByText('每批自动提交条数')).toBeNull();

  fireEvent.click(enabled);
  expect(await screen.findByText('每批自动提交条数')).toBeTruthy();
  expect(screen.getByText('单剧累计出片上限')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
  await waitFor(() => { expect(api.update).toHaveBeenCalledTimes(1); });
  const params = api.update.mock.calls[0]?.[0] as { values: Record<string, string> };
  expect(params.values).toEqual({ 'autopilot.enabled_global': 'true' });
});

it('带 sec-autopilot 锚点进入时，分区渲染后滚动定位到自动出片区', async () => {
  api.get.mockResolvedValue(VALUES);
  api.listStyles.mockResolvedValue([]);
  api.listPresets.mockResolvedValue([]);
  const scrollIntoView = vi.fn();
  HTMLElement.prototype.scrollIntoView = scrollIntoView;

  page('/settings#sec-autopilot');

  expect(await screen.findByText('无人值守出片')).toBeTruthy();
  await waitFor(() => { expect(scrollIntoView).toHaveBeenCalledTimes(1); });
  const target = scrollIntoView.mock.instances[0] as HTMLElement;
  expect(target.id).toBe('sec-autopilot');
});
