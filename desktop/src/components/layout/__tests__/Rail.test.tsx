// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { Rail } from '../Rail';

function renderRail(collapsed = false): { onToggle: ReturnType<typeof vi.fn> } {
  cleanup();
  const onToggle = vi.fn();
  render(
    <MemoryRouter initialEntries={['/']}>
      <Rail collapsed={collapsed} onToggle={onToggle} />
    </MemoryRouter>,
  );
  return { onToggle };
}

describe('全局侧边栏', () => {
  it('展开时显示分组、完整导航名称和当前位置', () => {
    renderRail();
    expect(screen.getByRole('navigation', { name: '创作空间' })).toBeTruthy();
    const configNav = screen.getByRole('navigation', { name: '资产与引擎' });
    expect(configNav).toBeTruthy();
    expect(within(configNav).queryByRole('button', { name: /帮助与关于/ })).toBeNull();
    expect(screen.getByRole('navigation', { name: '帮助与关于' })).toBeTruthy();
    expect(screen.getByRole('button', { name: /帮助与关于/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /文案中心/ })).toBeTruthy();
    expect(
      screen.getByRole('button', { name: /工作台/ }).getAttribute('aria-current'),
    ).toBe('page');
  });

  it('点击折叠按钮时通知外壳切换', () => {
    const { onToggle } = renderRail();
    fireEvent.click(screen.getByRole('button', { name: '收起侧边栏' }));
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it('收起态为导航项提供名称提示', () => {
    renderRail(true);
    expect(screen.getByRole('button', { name: '展开侧边栏' })).toBeTruthy();
    expect(
      screen.getByRole('button', { name: /文案中心/ }).getAttribute('title'),
    ).toBe('文案中心');
  });
});
