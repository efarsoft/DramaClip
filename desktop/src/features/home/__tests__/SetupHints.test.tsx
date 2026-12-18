/** 无剧空态的可关闭环境提示：未就绪项、加载中沉默、全就绪消失、关闭持久化。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { SetupHints } from '../SetupHints';

const DISMISS_KEY = 'dramaclip.setup-hints-dismissed-v1';

function asr(status: string, required = true): ModelInfo {
  return { kind: 'asr', required, status } as unknown as ModelInfo;
}

function renderHints(props: {
  models?: ModelInfo[] | null;
  llmBaseUrl?: string;
  onNavigate?: (path: string) => void;
} = {}) {
  const onNavigate = props.onNavigate ?? vi.fn();
  const view = render(
    <SetupHints
      models={props.models === undefined ? null : props.models}
      llmBaseUrl={props.llmBaseUrl ?? ''}
      onNavigate={onNavigate}
    />,
  );
  return { ...view, onNavigate };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(cleanup);

describe('SetupHints', () => {
  it('模型账未取回来时只提示 LLM，不把加载中误报成未安装', () => {
    renderHints({ models: null, llmBaseUrl: '' });
    expect(screen.getByText(/文案引擎未配置/)).toBeTruthy();
    expect(screen.queryByText(/识别模型未安装/)).toBeNull();
  });

  it('ASR 与 LLM 都缺时给出两条，并把动作跳到对应引擎页', () => {
    const { onNavigate } = renderHints({ models: [asr('missing')], llmBaseUrl: '' });

    fireEvent.click(screen.getByRole('button', { name: '去下载' }));
    expect(onNavigate).toHaveBeenCalledWith('/engines/asr');

    fireEvent.click(screen.getByRole('button', { name: '去配置' }));
    expect(onNavigate).toHaveBeenCalledWith('/engines/llm');
  });

  it('必需模型已装且 LLM 已配置时不渲染', () => {
    const { container } = renderHints({
      models: [asr('installed')],
      llmBaseUrl: 'http://llm.example',
    });
    expect(container.childElementCount).toBe(0);
  });

  it('非必需模型缺失不触发提示（口径与待办一致：只看 required）', () => {
    const { container } = renderHints({
      models: [asr('missing', false)],
      llmBaseUrl: 'http://llm.example',
    });
    expect(container.childElementCount).toBe(0);
  });

  it('点关闭后当次消失并写入偏好，重挂载不再出现', () => {
    const { unmount } = renderHints({ models: [asr('missing')], llmBaseUrl: '' });
    expect(screen.getByRole('region', { name: '环境准备提示' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '关闭环境提示' }));
    expect(screen.queryByRole('region', { name: '环境准备提示' })).toBeNull();
    expect(window.localStorage.getItem(DISMISS_KEY)).toBe('1');

    unmount();
    renderHints({ models: [asr('missing')], llmBaseUrl: '' });
    expect(screen.queryByRole('region', { name: '环境准备提示' })).toBeNull();
  });

  it('已有关闭偏好时直接不渲染', () => {
    window.localStorage.setItem(DISMISS_KEY, '1');
    const { container } = renderHints({ models: [asr('missing')], llmBaseUrl: '' });
    expect(container.childElementCount).toBe(0);
  });
});
