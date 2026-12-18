/** 右栏：描述 + 默认展开的正文；改过的条目默认进差异分段；重置需二次确认。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { PromptDetail } from '../PromptDetail';

beforeAll(() => {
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

afterEach(cleanup);

const PLAIN: PromptInfo = {
  key: 'prompt.genre_system',
  title: '题材分类',
  description: '每集分析都跑一次，判定该集主导题材。',
  default: '默认正文一\n默认正文二',
  current: '默认正文一\n默认正文二',
  overridden: false,
  stage: 'analysis',
};

const CHANGED: PromptInfo = {
  ...PLAIN,
  current: '默认正文一\n我改成这句',
  overridden: true,
};

function renderDetail(info: PromptInfo, onReset: () => void = () => undefined): void {
  render(<PromptDetail info={info} onEdit={() => undefined} onReset={onReset} />);
}

describe('PromptDetail', () => {
  it('给人话描述，并直接展开正文（不再藏在「查看全文」后）', () => {
    renderDetail(PLAIN);
    expect(screen.getByText(PLAIN.description)).not.toBeNull();
    expect(screen.getByText(/默认正文一/)).not.toBeNull();
    expect(screen.queryByText('查看全文')).toBeNull();
  });

  it('未覆盖时不出现差异分段，也没有重置按钮', () => {
    renderDetail(PLAIN);
    expect(screen.queryByText('改动对比')).toBeNull();
    expect(screen.queryByText('重置')).toBeNull();
  });

  it('有覆盖时默认展示差异：改了 N 行、增删计数与变化行', () => {
    renderDetail(CHANGED);
    expect(document.body.textContent).toContain('和默认比，改了 2 行');
    expect(document.body.textContent).toContain('+1 −1');
    expect(screen.getByText('我改成这句')).not.toBeNull();
    expect(screen.getByRole('button', { name: /重置/ })).not.toBeNull();
  });

  it('可切到「当前内容」分段阅读完整现值', () => {
    renderDetail(CHANGED);
    fireEvent.click(screen.getByText('当前内容'));
    // 正文块保留换行完整渲染
    expect(screen.getByText(/我改成这句/)).not.toBeNull();
  });

  it('编辑把这条交回容器', () => {
    const onEdit = vi.fn();
    render(<PromptDetail info={CHANGED} onEdit={onEdit} onReset={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: /编辑/ }));
    expect(onEdit).toHaveBeenCalledWith(CHANGED);
  });

  it('重置需在确认气泡里二次确认，确认后才交回容器', async () => {
    const onReset = vi.fn();
    renderDetail(CHANGED, onReset);
    fireEvent.click(screen.getByRole('button', { name: /重置/ }));
    // 第一次点击只打开确认，不立即重置（重置会丢弃自定义）
    expect(onReset).not.toHaveBeenCalled();
    const confirm = await screen.findByRole('button', { name: '确认重置' });
    fireEvent.click(confirm);
    await waitFor(() => {
      expect(onReset).toHaveBeenCalledWith(CHANGED);
    });
  });
});
