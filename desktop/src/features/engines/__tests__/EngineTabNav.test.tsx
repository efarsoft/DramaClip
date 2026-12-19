/** 二级导航 IA：分「总览 / 创作引擎」两组，七个页签齐全，点击回传 key；状态点按入参渲染。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { EngineTabNav } from '../EngineTabNav';

afterEach(cleanup);

describe('EngineTabNav', () => {
  it('渲染两个分组与七个页签', () => {
    render(<EngineTabNav tab="overview" onPick={() => undefined} />);
    expect(screen.getByText('总览')).toBeTruthy();
    expect(screen.getByText('创作引擎')).toBeTruthy();
    for (const name of [
      /开工总览/,
      /运行环境/,
      /文案模型 LLM/,
      /语音识别 ASR/,
      /配音 TTS/,
      /画面理解 VL/,
      /配乐 BGM/,
    ]) {
      expect(screen.getByRole('button', { name })).toBeTruthy();
    }
  });

  it('点击页签把 key 回传', () => {
    const onPick = vi.fn();
    render(<EngineTabNav tab="overview" onPick={onPick} />);
    fireEvent.click(screen.getByRole('button', { name: /语音识别 ASR/ }));
    expect(onPick).toHaveBeenCalledWith('asr');
  });

  it('当前页带 aria-current，状态点对辅助技术隐藏', () => {
    render(<EngineTabNav tab="llm" onPick={() => undefined} dots={{ llm: 'bad' }} />);
    expect(screen.getByRole('button', { name: /文案模型 LLM/ }).getAttribute('aria-current')).toBe('page');
    const nav = screen.getByRole('navigation', { name: '引擎分区' });
    expect(nav.querySelectorAll('span[aria-hidden="true"]').length).toBeGreaterThan(0);
  });
});
