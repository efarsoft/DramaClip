// @vitest-environment jsdom
/**
 * 顶栏不再承载在跑作业胶囊：全局作业状态的唯一常驻入口是底部状态栏任务段。
 * 钉住收敛结果，避免有人把「仅渲染」的第二套计数加回顶栏。
 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { TitleBar } from '../TitleBar';

vi.mock('../../../services/client', () => ({
  projectApi: { list: vi.fn(() => Promise.resolve([])) },
  windowControl: vi.fn(() => Promise.resolve()),
}));

function renderBar(): void {
  render(
    <MemoryRouter initialEntries={['/dramas/p1?focus=exports']}>
      <TitleBar />
    </MemoryRouter>,
  );
}

afterEach(cleanup);

describe('TitleBar 作业指示收敛', () => {
  it('不渲染渲染中胶囊，面包屑与剧搜索仍在', () => {
    renderBar();
    // 先确认顶栏主体确实渲染，避免「查不到胶囊」只是因为整个组件崩了。
    expect(screen.getByLabelText('搜索剧并跳转')).toBeTruthy();
    expect(screen.getByText('剧库')).toBeTruthy();
    expect(screen.queryByText(/渲染中/)).toBeNull();
  });
});
