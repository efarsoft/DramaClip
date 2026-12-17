// @vitest-environment jsdom
/** 右栏环境行的占位口径：`…` 只准出现在还活着的过程里；目录取到后如实给结论。 */
import { App as AntdApp } from 'antd';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { EnvPanel } from '../EnvPanel';

const ASR_MODEL: ModelInfo = {
  model_id: 'audiocpp-moss-asr', kind: 'asr', engine: 'audiocpp', repo_id: 'x/y',
  name: '本地识别', required: true, status: 'installed', size_label: '~1.7GB', engine_ready: true,
};

function panel(models: ModelInfo[] | null): void {
  render(
    <AntdApp>
      <MemoryRouter>
        <EnvPanel models={models} llmBaseUrl="https://x" ttsEngine="edge" />
      </MemoryRouter>
    </AntdApp>,
  );
}

afterEach(cleanup);

describe('环境就绪度行', () => {
  it('目录还在取：识别行留「…」（这才是活着的过程）', () => {
    panel(null);
    const row = screen.getByText('ASR 语音识别').closest('div');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText('…')).toBeTruthy();
  });

  it('目录取到了却没有必装识别模型：如实 — + 原因', () => {
    panel([]);
    expect(screen.getByText('— · 目录里没有必装识别模型')).toBeTruthy();
  });

  it('必装模型已装：显示已安装 · 名称', () => {
    panel([ASR_MODEL]);
    expect(screen.getByText('已安装 · 本地识别')).toBeTruthy();
  });
});