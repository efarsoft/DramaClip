// @vitest-environment jsdom
/**
 * LLM 页顶部“未配置编剧模型”警告必须按真实启用状态显示：
 * 已有启用端点（如 DeepSeek 使用中）时不得常驻，避免与端点卡自相矛盾。
 */
import { App as AntdApp } from 'antd';
import { cleanup, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LlmTab } from '../LlmTab';
import type { EngineConfig } from '@dramaclip/protocol';

const mocks = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock('../../../services/client', () => ({
  engineConfigsApi: {
    list: mocks.list,
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
    enableLocal: vi.fn(() => Promise.resolve({ ok: true })),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
  },
}));

beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {
      // jsdom 不做媒体查询
    },
    removeListener: () => {
      // 同上
    },
    addEventListener: () => {
      // 同上
    },
    removeEventListener: () => {
      // 同上
    },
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

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function endpoint(enabled: 0 | 1, name: string): EngineConfig {
  return {
    id: `c-${name}`,
    domain: 'llm',
    name,
    base_url: 'https://api.example.com/v1',
    model: 'demo-model',
    enabled,
    api_key_masked: 'sk-***',
  };
}

function renderTab(): void {
  function Wrapper({ children }: { children: ReactNode }): ReactNode {
    return <AntdApp>{children}</AntdApp>;
  }
  render(<LlmTab onChanged={() => undefined} />, { wrapper: Wrapper });
}

describe('LlmTab 未配置警告', () => {
  it('存在启用端点时不显示警告', async () => {
    mocks.list.mockResolvedValue({ configs: [endpoint(1, 'DeepSeek')] });
    renderTab();

    // 等端点卡渲染，确认 list 已落定，避免“加载中本就不显示”的假阳性。
    expect(await screen.findByText('DeepSeek')).toBeTruthy();
    expect(mocks.list).toHaveBeenCalledWith('llm');
    expect(screen.queryByText(/未配置编剧模型/)).toBeNull();
  });

  it.each([
    ['全部未启用', [endpoint(0, 'DeepSeek')]],
    ['没有任何端点', []],
  ])('%s时显示警告', async (_label, configs) => {
    mocks.list.mockResolvedValue({ configs });
    renderTab();

    expect(await screen.findByText(/未配置编剧模型/)).toBeTruthy();
  });
});
