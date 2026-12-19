import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ActiveEngineCard } from '../ActiveEngineCard';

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
