// @vitest-environment jsdom
/**
 * 总览页对齐改版原型的行为合同：
 * 域卡用标题药丸徽章 + 灰色现状 + 个性化 CTA（VL「去看看」/BGM「去生成」），
 * BGM 主动作落到资源库生成抽屉；模型资产给分域字节分布与「储备」口径。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type * as ReactRouterDom from 'react-router-dom';
import type { ModelInfo } from '@dramaclip/protocol';
import { OverviewTab } from '../OverviewTab';

const mocks = vi.hoisted(() => ({ navigate: vi.fn() }));

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof ReactRouterDom>();
  return { ...actual, useNavigate: () => mocks.navigate };
});

vi.mock('../../../services/client', () => ({
  enginesApi: { selftest: vi.fn(() => Promise.resolve({ ok: true })) },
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

const noop = (): void => {
  // 接线测试不落库
};

function renderOverview(models: readonly ModelInfo[] = []): void {
  render(
    <AntdApp>
      <OverviewTab
        models={models}
        settings={{}}
        reports={new Map()}
        selftests={{}}
        ffmpegVersion="8.1.1"
        onChanged={noop}
        onVerify={noop}
        llmConfigActive={false}
      />
    </AntdApp>,
  );
}

afterEach(() => {
  cleanup();
  mocks.navigate.mockClear();
});

describe('总览域卡', () => {
  it('未配置/可选域给药丸徽章，CTA 按域区分（去看看 / 去生成）', () => {
    renderOverview();

    expect(screen.getByText('未配置')).toBeTruthy();
    expect(screen.getAllByText('可选').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('去看看')).toBeTruthy();
    expect(screen.getByText('去生成')).toBeTruthy();
    // 旧实现把可选域统一成「去调整」，这里不应再出现 VL/BGM 的这一文案
    expect(screen.queryByText('去调整')).toBeNull();
  });

  it('点 BGM 卡跳到资源库并带生成抽屉深链', () => {
    renderOverview();

    fireEvent.click(screen.getByRole('button', { name: /配乐 BGM/ }));
    expect(mocks.navigate).toHaveBeenCalledWith('/assets/bgm?generate=1');
  });

  it('模型资产展示储备口径与分域落盘字节分布', () => {
    const gb = 1024 ** 3;
    const models = [
      { model_id: 'asr-1', kind: 'asr', engine_ready: true, status: 'installed', size_bytes: 2.77 * gb },
      { model_id: 'tts-1', kind: 'tts', engine_ready: true, status: 'installed', size_bytes: 6.1 * gb },
    ] as unknown as ModelInfo[];
    renderOverview(models);

    expect(screen.getByText('引擎未接入（储备）')).toBeTruthy();
    expect(screen.getByText(/语音 2\.77GB/)).toBeTruthy();
    expect(screen.getByText(/配音 6\.10GB/)).toBeTruthy();
  });

  it('开工卡标题行给出口径说明', () => {
    renderOverview();
    expect(screen.getByText('文件校验 + 能力自检都通过才算就绪')).toBeTruthy();
  });
});
