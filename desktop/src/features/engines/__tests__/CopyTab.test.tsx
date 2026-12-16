// @vitest-environment jsdom
/** 文案中心把 LLM、全局提示词、自定义方案放在同一治理面，并明示优先级与生效范围。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CopyTab } from '../CopyTab';

vi.mock('../LlmTab', () => ({ LlmTab: () => <div>LLM 配置内容</div> }));
vi.mock('../PromptsTab', () => ({ PromptsTab: () => <div>全局提示词内容</div> }));
vi.mock('../../narration/VariantManager', () => ({
  VariantManagerPanel: () => <div>自定义方案内容</div>,
}));

beforeAll(() => {
  class NoResizeObserver {
    observe(): void {
      // jsdom 不做布局，尺寸观察交给真浏览器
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

afterEach(cleanup);

function show(entry = '/copy', state?: { section?: string }): void {
  render(
    <MemoryRouter initialEntries={[{ pathname: entry, state }]}>
      <AntdApp><CopyTab /></AntdApp>
    </MemoryRouter>,
  );
}

describe('文案中心', () => {
  it('默认展示模型与端点，并常驻优先级/生效范围说明', () => {
    show();
    expect(screen.getByText(/生效优先级：自定义方案槽位 > 全局提示词 > 代码默认/)).toBeTruthy();
    expect(screen.getByText(/已生成方案是快照/)).toBeTruthy();
    expect(screen.getByText('LLM 配置内容')).toBeTruthy();
  });

  it('三个子页签可切换', () => {
    show();
    fireEvent.click(screen.getByRole('tab', { name: '全局提示词' }));
    expect(screen.getByText('全局提示词内容')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: '自定义方案' }));
    expect(screen.getByText('自定义方案内容')).toBeTruthy();
  });

  it('旧 prompts 深链带来的 state 直接落全局提示词', () => {
    show('/copy', { section: 'prompts' });
    expect(screen.getByText('全局提示词内容')).toBeTruthy();
  });
});
