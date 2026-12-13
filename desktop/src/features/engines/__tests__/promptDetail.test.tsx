/** 右栏：描述先给结论，原文按需展开，改过才出现 diff。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { PromptDetail } from '../PromptDetail';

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

function renderDetail(info: PromptInfo): void {
  render(<PromptDetail info={info} onEdit={() => undefined} onReset={() => undefined} />);
}

describe('PromptDetail', () => {
  it('先给人话描述，不把 prompt 原文铺在面上', () => {
    renderDetail(PLAIN);
    expect(screen.getByText(PLAIN.description)).not.toBeNull();
    expect(screen.queryByText(/默认正文一/)).toBeNull();
  });

  it('点「查看全文」才显示原文，再点收起', () => {
    renderDetail(PLAIN);
    fireEvent.click(screen.getByText('查看全文'));
    expect(screen.getByText(/默认正文一/)).not.toBeNull();
    fireEvent.click(screen.getByText('收起全文'));
    expect(screen.queryByText(/默认正文一/)).toBeNull();
  });

  it('没覆盖时不出现 diff 区，也没有重置按钮', () => {
    renderDetail(PLAIN);
    expect(document.body.textContent).not.toContain('和默认比');
    expect(screen.queryByText('重置')).toBeNull();
  });

  it('有覆盖时给「改了 N 行」和增删计数，并把变化行画出来', () => {
    renderDetail(CHANGED);
    expect(document.body.textContent).toContain('和默认比，改了 2 行');
    expect(document.body.textContent).toContain('+1 −1');
    expect(screen.getByText('我改成这句')).not.toBeNull();
    expect(screen.getByText('重置')).not.toBeNull();
  });

  it('编辑与重置都把这条交回容器', () => {
    const onEdit = vi.fn();
    const onReset = vi.fn();
    render(<PromptDetail info={CHANGED} onEdit={onEdit} onReset={onReset} />);
    fireEvent.click(screen.getByText('编辑'));
    expect(onEdit).toHaveBeenCalledWith(CHANGED);
    fireEvent.click(screen.getByText('重置'));
    expect(onReset).toHaveBeenCalledWith(CHANGED);
  });
});
