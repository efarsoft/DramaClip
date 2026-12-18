/** 待办列表：每条必须带一个能点的动作（规格 §4.1「不是通知」）。 */
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TodoList } from '../TodoList';
import type { TodoItem } from '../todos';

afterEach(cleanup);

function item(over: Partial<TodoItem> = {}): TodoItem {
  return {
    key: 'k1',
    text: '《A》分析任务失败',
    detail: 'ffmpeg 退出码 1',
    severity: 'error',
    action: { kind: 'navigate', label: '去处理', path: '/drama/p1?focus=analysis' },
    ...over,
  };
}

function renderList(items: readonly TodoItem[], envReady: boolean | null = true) {
  const onNavigate = vi.fn();
  const onRestartService = vi.fn();
  const view = render(
    <MemoryRouter>
      <TodoList
        items={items}
        envReady={envReady}
        onNavigate={onNavigate}
        onRestartService={onRestartService}
      />
    </MemoryRouter>,
  );
  return { ...view, onNavigate, onRestartService };
}

function dotBackground(container: HTMLElement): string {
  const dot = container.querySelector('[data-testid="severity-dot"]');
  expect(dot).not.toBeNull();
  return (dot as HTMLElement).style.background;
}

describe('TodoList', () => {
  it('空数组也常驻面板，env-strip 就绪时说「均可用」并链接引擎中心', () => {
    const { onNavigate } = renderList([], true);
    expect(screen.getByText('今日待办')).toBeTruthy();
    expect(screen.getByText('0 条')).toBeTruthy();
    expect(screen.getByText('LLM、ASR、TTS 均可用')).toBeTruthy();
    screen.getByRole('button', { name: '引擎中心' }).click();
    expect(onNavigate).toHaveBeenCalledWith('/engines');
  });

  it('envReady=null 就绪度沉默，envReady=false 只说有待配置项', () => {
    renderList([], null);
    expect(screen.getByText('引擎就绪度待服务端汇总')).toBeTruthy();
    cleanup();
    renderList([], false);
    expect(screen.getByText('LLM、ASR 或 TTS 有待配置项')).toBeTruthy();
  });

  it('每条渲染结论文本与动作按钮，并在 extra 里报条数', () => {
    renderList([
      item(),
      item({ key: 'k2', text: '第二条', action: { kind: 'navigate', label: '去下载', path: '/engines/asr' } }),
    ]);
    expect(screen.getByText('《A》分析任务失败')).toBeTruthy();
    expect(screen.getByText('第二条')).toBeTruthy();
    expect(screen.getByRole('button', { name: '去处理' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '去下载' })).toBeTruthy();
    expect(screen.getByText('2 条')).toBeTruthy();
  });

  it('navigate 动作点下去带着目标路径回调', () => {
    const { onNavigate } = renderList([item()]);
    screen.getByRole('button', { name: '去处理' }).click();
    expect(onNavigate).toHaveBeenCalledWith('/drama/p1?focus=analysis');
  });

  it('restart-service 动作触发重启回调，不试图导航', () => {
    const { onNavigate, onRestartService } = renderList([
      item({ key: 'svc', action: { kind: 'restart-service', label: '重启服务' } }),
    ]);
    screen.getByRole('button', { name: '重启服务' }).click();
    expect(onRestartService).toHaveBeenCalledTimes(1);
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it('detail 非空时原文进可见文本第二行，折行不截断（H3 §3.1：挂 title 等于没挂）', () => {
    const long = 'x'.repeat(300);
    const { container } = renderList([item({ detail: long })]);
    expect(screen.getByText(long)).toBeTruthy();
    expect(container.querySelector('[title=""]')).toBeNull();
  });

  it('detail 为空时不渲染原因行，只留结论一行', () => {
    const { container } = renderList([item({ detail: '' })]);
    expect(container.querySelector('[title=""]')).toBeNull();
    expect(screen.getByText('《A》分析任务失败')).toBeTruthy();
  });

  it('error 用 status/error（#F87171），不用钩子红 #FF4D4F', () => {
    const { container } = renderList([item({ severity: 'error' })]);
    expect(dotBackground(container)).toBe('rgb(248, 113, 113)'); // #F87171
  });

  it('warning 用 status/warning、info 用 status/info（规格 §3.2）', () => {
    const warning = renderList([item({ severity: 'warning' })]);
    expect(dotBackground(warning.container)).toBe('rgb(251, 191, 36)'); // #FBBF24
    cleanup();
    const info = renderList([item({ severity: 'info' })]);
    expect(dotBackground(info.container)).toBe('rgb(96, 165, 250)'); // #60A5FA
  });
});
