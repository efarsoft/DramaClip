// @vitest-environment jsdom
/** 文案中心只治理提示词模板与出片预设；文案模型端点已迁到引擎中心，页内留跳转入口。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CopyTab } from '../CopyTab';

vi.mock('../PromptsTab', () => ({ PromptsTab: () => <div>提示词模板内容</div> }));
vi.mock('../../narration/TemplateManager', () => ({
  TemplateManagerPanel: () => <div>出片预设内容</div>,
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
      <AntdApp>
        <Routes>
          <Route path="/copy" element={<CopyTab />} />
          <Route path="/engines/llm" element={<div>引擎文案模型页</div>} />
        </Routes>
      </AntdApp>
    </MemoryRouter>,
  );
}

describe('文案中心', () => {
  it('默认落提示词模板，并常驻优先级/生效范围说明', () => {
    show();
    expect(screen.getByText(/生效优先级：出片预设槽位 > 提示词模板 > 代码默认/)).toBeTruthy();
    expect(screen.getByText(/已生成方案是快照/)).toBeTruthy();
    expect(screen.getByText('提示词模板内容')).toBeTruthy();
  });

  it('两个子页签可切换', () => {
    show();
    fireEvent.click(screen.getByRole('tab', { name: '出片预设' }));
    expect(screen.getByText('出片预设内容')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: '提示词模板' }));
    expect(screen.getByText('提示词模板内容')).toBeTruthy();
  });

  it('旧 prompts 深链带来的 state 直接落提示词模板', () => {
    show('/copy', { section: 'prompts' });
    expect(screen.getByText('提示词模板内容')).toBeTruthy();
  });

  it('旧 models 段不再留在本页，统一落提示词模板', () => {
    show('/copy', { section: 'models' });
    expect(screen.getByText('提示词模板内容')).toBeTruthy();
    expect(screen.queryByText('LLM 配置内容')).toBeNull();
  });

  it('提供跳转入口到引擎中心的文案模型页', () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: /文案模型在「引擎」中配置/ }));
    expect(screen.getByText('引擎文案模型页')).toBeTruthy();
  });
});
