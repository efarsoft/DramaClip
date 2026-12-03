/** 引擎中心总览四域卡是主入口：鼠标点得动，键盘也要进得去。
 *  判据：可点卡有角色与动作名；Enter / Space 与 onClick 同一条路。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SectionCard } from '../AssetKit';

describe('引擎中心 · 可点卡壳', () => {
  afterEach(cleanup);

  it('整卡可点 → 暴露 button 角色与动作名，键盘 Enter 触发', () => {
    const onClick = vi.fn();
    render(
      <SectionCard onClick={onClick} label="语音识别 ASR">
        <span>语音识别 ASR</span>
      </SectionCard>,
    );
    const card = screen.getByRole('button', { name: '语音识别 ASR' });
    fireEvent.keyDown(card, { key: 'Enter' });
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('不可点卡不冒充按钮', () => {
    render(
      <SectionCard>
        <span>模型资产</span>
      </SectionCard>,
    );
    expect(screen.queryByRole('button')).toBeNull();
  });
});
