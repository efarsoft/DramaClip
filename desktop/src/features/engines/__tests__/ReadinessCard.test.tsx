/** 开工就绪度四格：可切域的格子键盘要能进、Enter 要走同一条 onGo；
 *  没有落点的格子（如未接线的渲染）不许冒充按钮。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ReadinessCard } from '../ReadinessCard';
import type { ReadinessStep } from '../workReadiness';

const STEPS: ReadinessStep[] = [
  { key: 'asr', index: '①', label: '转写', detail: '语音识别 · 就绪', ok: true, tab: 'asr' },
  { key: 'llm', index: '②', label: '文案', detail: '未配置', ok: false, tab: 'llm' },
  { key: 'tts', index: '③', label: '配音', detail: '未装', ok: false, tab: 'tts' },
  { key: 'render', index: '④', label: '渲染', detail: '无落点', ok: false, tab: null },
];

describe('开工就绪度 · 四格键盘', () => {
  afterEach(cleanup);

  it('可切域的格子有 button 角色与动作名，Enter 触发 onGo', () => {
    const onGo = vi.fn();
    render(<ReadinessCard steps={STEPS} models={[]} reports={new Map()} onGo={onGo} />);
    const step = screen.getByRole('button', { name: '② 文案：未配置' });
    fireEvent.keyDown(step, { key: 'Enter' });
    expect(onGo).toHaveBeenCalledWith('llm');
  });

  it('没有落点的格子不冒充按钮', () => {
    render(<ReadinessCard steps={STEPS} models={[]} reports={new Map()} onGo={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /④ 渲染/ })).toBeNull();
  });
});
