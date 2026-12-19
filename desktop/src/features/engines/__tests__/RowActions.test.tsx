// @vitest-environment jsdom
/**
 * 已落盘资产行的次级动作收进「更多」菜单：
 * 打开目录直接调桥接；删除走全局确认框（菜单项会卸载，不能用锚定 Popconfirm），
 * 确认后才调 remove 并刷新；体检仍外露。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { RowActions } from '../RowActions';

const api = vi.hoisted(() => ({
  remove: vi.fn(),
  reveal: vi.fn(),
  selftest: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  modelsApi: { remove: api.remove },
  enginesApi: { selftest: api.selftest },
  revealInFolder: api.reveal,
}));

beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }));
  class NoResizeObserver {
    observe(): void {
      // jsdom 不做布局
    }

    unobserve(): void {
      // 同上
    }

    disconnect(): void {
      // 同上
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

const model = {
  model_id: 'm1',
  name: 'Moss ASR',
  kind: 'asr',
  status: 'installed',
  engine_ready: false,
  path: 'D:/models/m1',
} as unknown as ModelInfo;

function renderActions(): {
  onToggleDetail: ReturnType<typeof vi.fn>;
  onActivate: ReturnType<typeof vi.fn>;
  onChanged: ReturnType<typeof vi.fn>;
  onVerify: ReturnType<typeof vi.fn>;
} {
  const onToggleDetail = vi.fn();
  const onActivate = vi.fn();
  const onChanged = vi.fn();
  const onVerify = vi.fn();
  render(
    <AntdApp>
      <RowActions
        model={model}
        state="ready"
        report={undefined}
        selftest={undefined}
        detail={false}
        onToggleDetail={onToggleDetail}
        onActivate={onActivate}
        onChanged={onChanged}
        onVerify={onVerify}
      />
    </AntdApp>,
  );
  return { onToggleDetail, onActivate, onChanged, onVerify };
}

function openMoreMenu(): void {
  fireEvent.click(screen.getByRole('button', { name: '更多操作' }));
}

beforeEach(() => {
  api.remove.mockReset();
  api.reveal.mockReset();
  api.selftest.mockReset();
});

afterEach(() => {
  cleanup();
  // 命令式 modal 挂在 document.body 的独立 portal 上，jsdom 不跑退场动画，手动清场。
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('RowActions 更多菜单', () => {
  it('体检按钮外露，点击展开明细并触发校验', () => {
    const { onToggleDetail, onVerify } = renderActions();
    fireEvent.click(screen.getByRole('button', { name: '体检' }));
    expect(onToggleDetail).toHaveBeenCalledTimes(1);
    expect(onVerify).toHaveBeenCalledWith('m1');
  });

  it('菜单里的「打开目录」调用目录桥接', async () => {
    renderActions();
    openMoreMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /打开目录/ }));
    expect(api.reveal).toHaveBeenCalledWith('D:/models/m1');
  });

  it('删除需在全局确认框二次确认，确认后才 remove 并刷新', async () => {
    api.remove.mockResolvedValue(undefined);
    const { onChanged } = renderActions();

    openMoreMenu();
    fireEvent.click(await screen.findByText('删除'));

    expect((await screen.findAllByText('删除模型')).length).toBeGreaterThan(0);
    expect(api.remove).not.toHaveBeenCalled();

    fireEvent.click(await screen.findByRole('button', { name: /删\s*除/ }));
    await waitFor(() => {
      expect(api.remove).toHaveBeenCalledWith('m1');
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  it('确认框点取消不删除', async () => {
    renderActions();
    openMoreMenu();
    fireEvent.click(await screen.findByText('删除'));

    expect((await screen.findAllByText('删除模型')).length).toBeGreaterThan(0);
    fireEvent.click(await screen.findByRole('button', { name: /取\s*消/ }));
    expect(api.remove).not.toHaveBeenCalled();
  });
});
