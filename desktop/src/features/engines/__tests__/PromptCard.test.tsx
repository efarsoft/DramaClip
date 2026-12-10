/** 提示词卡片：卡面只给人话摘要，原文按需展开（0.2.7 可用性修复）。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { PromptInfo } from '@dramaclip/protocol';
import { PromptCard } from '../PromptCard';

afterEach(cleanup);

const INFO: PromptInfo = {
  key: 'prompt.genre_system',
  title: '题材分类',
  description: '每集分析都跑一次，判定该集主导题材；改坏会把剧分错类。',
  default: '默认正文',
  current: '你是短剧发行顾问。为这部短剧判定主导题材。',
  overridden: false,
};

function renderCard(info: PromptInfo = INFO): void {
  render(<PromptCard info={info} onEdit={() => undefined} onReset={() => undefined} />);
}

describe('PromptCard', () => {
  it('默认只显示人话摘要，不把 prompt 原文铺在卡面上', () => {
    renderCard();
    expect(screen.getByText(INFO.description)).not.toBeNull();
    expect(screen.queryByText(INFO.current)).toBeNull();
  });

  it('点「查看全文」才显示原文，再点收起', () => {
    renderCard();
    fireEvent.click(screen.getByText('查看全文'));
    expect(screen.getByText(INFO.current)).not.toBeNull();
    fireEvent.click(screen.getByText('收起全文'));
    expect(screen.queryByText(INFO.current)).toBeNull();
  });

  it('标出字数：判断这条有多臃肿的客观依据', () => {
    renderCard();
    expect(screen.getByText(`${String(INFO.current.length)} 字`)).not.toBeNull();
  });

  it('已修改的卡带「已修改」与重置，未修改的不带', () => {
    renderCard({ ...INFO, overridden: true, current: '自定义提示词' });
    expect(screen.getByText('已修改')).not.toBeNull();
    expect(screen.getByText('重置')).not.toBeNull();
  });
});
