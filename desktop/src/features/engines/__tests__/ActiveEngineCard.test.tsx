import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { ActiveEngineCard } from '../ActiveEngineCard';

afterEach(() => {
  cleanup();
});

describe('ActiveEngineCard · 技术说明折叠', () => {
  it('未给折叠标题时补语保持常显，不渲染折叠区', () => {
    render(
      <ActiveEngineCard
        domain="语音识别 ASR"
        title="模型"
        state={null}
        props={[]}
        footnote="一段普通说明"
      />,
    );
    expect(screen.getByText('一段普通说明')).toBeTruthy();
    expect(document.querySelector('details')).toBeNull();
  });

  it('给了折叠标题时默认收起，正文仍保留在 DOM 中（只折叠不删除）', () => {
    render(
      <ActiveEngineCard
        domain="语音识别 ASR"
        title="模型"
        state={null}
        props={[]}
        footnoteLabel="设备回退与人声分离的代价"
        footnote="人声分离会多一道分离时间，失败自动回退原音轨。"
      />,
    );
    const details = document.querySelector('details');
    expect(details).not.toBeNull();
    expect(details?.hasAttribute('open')).toBe(false);
    expect(screen.getByText('设备回退与人声分离的代价')).toBeTruthy();
    expect(screen.getByText(/人声分离会多一道分离时间/)).toBeTruthy();
  });
});

describe('ActiveEngineCard · 当前生效药丸', () => {
  it('有生效引擎时默认显示', () => {
    render(<ActiveEngineCard domain="配音 TTS" title="Edge" state={null} props={[]} />);
    expect(screen.getByText('当前生效')).toBeTruthy();
  });

  it('currentTag=false 时隐藏（视觉轨关闭 / 尚未选引擎）', () => {
    render(
      <ActiveEngineCard
        domain="画面理解 VL"
        title="未启用（视觉轨关闭）"
        state={null}
        props={[]}
        currentTag={false}
      />,
    );
    expect(screen.queryByText('当前生效')).toBeNull();
  });
});
