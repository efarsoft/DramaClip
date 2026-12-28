// @vitest-environment jsdom
/**
 * 云端配置弹窗：渠道只决定协议地址/推荐模型，模型名必须可手填或拉取。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CloudConfigsPane } from '../CloudDomainUI';
import type { FormState } from '../CloudConfigModal';
import type { EngineConfigActions } from '../useEngineConfigs';

const modelsMock = vi
  .fn<
    (params: unknown) => Promise<{
      ok: boolean;
      models: { id: string; name?: string }[];
    }>
  >()
  .mockResolvedValue({
    ok: true,
    models: [{ id: 'qwen-audio-3.1-asr-flash-filetrans', name: 'Filetrans' }],
  });

vi.mock('../../../services/client', () => ({
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: [] })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
    enableLocal: vi.fn(() => Promise.resolve({ ok: true })),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
    models: (params: unknown) => modelsMock(params),
  },
}));

beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  }));
  class NoResizeObserver {
    observe(): void {
      return undefined;
    }

    unobserve(): void {
      return undefined;
    }

    disconnect(): void {
      return undefined;
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

const noop = (): void => undefined;

function actions(over: Partial<EngineConfigActions> = {}): EngineConfigActions {
  return {
    configs: [],
    loaded: true,
    saving: false,
    saveError: null,
    editing: null,
    adding: true,
    openAdd: noop,
    openEdit: noop,
    close: noop,
    save: noop,
    enable: noop,
    enableLocal: () => Promise.resolve(),
    remove: noop,
    ...over,
  };
}

function wrapper({ children }: { children: ReactNode }): ReactNode {
  return <AntdApp>{children}</AntdApp>;
}

function pane(domain: string, over: Partial<EngineConfigActions> = {}): void {
  render(<CloudConfigsPane domain={domain} actions={actions(over)} note="说明" />, { wrapper });
}

afterEach(() => {
  cleanup();
  modelsMock.mockClear();
});

describe('云端配置弹窗的渠道与模型字段', () => {
  it('ASR 默认选择百炼原生渠道，并填入推荐模型', () => {
    pane('asr_cloud');
    expect(screen.getByText('云端配置（百炼原生渠道）')).toBeTruthy();
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '名称' }).value).toBe('阿里百炼 ASR');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'API 地址' }).value).toBe('');
    expect(screen.getByRole<HTMLInputElement>('combobox', { name: '模型名' }).value).toBe(
      'qwen-audio-3.1-asr-flash',
    );
  });

  it('切换 Groq 渠道只改协议地址和推荐模型，标题切到 OpenAI 兼容', () => {
    pane('asr_cloud');
    fireEvent.mouseDown(screen.getByLabelText('渠道'));
    fireEvent.click(screen.getByText('Groq（OpenAI 兼容音频端点）'));

    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '名称' }).value).toBe('Groq Whisper');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'API 地址' }).value).toBe(
      'https://api.groq.com/openai/v1',
    );
    expect(screen.getByRole<HTMLInputElement>('combobox', { name: '模型名' }).value).toBe(
      'whisper-large-v3-turbo',
    );
    expect(screen.getByText('端点配置（OpenAI 兼容）')).toBeTruthy();
  });

  it('模型名可以脱离预设自由输入并原样保存', () => {
    const save = vi.fn<(form: FormState) => void>();
    pane('asr_cloud', { save });
    const model = screen.getByRole<HTMLInputElement>('combobox', { name: '模型名' });
    fireEvent.change(model, { target: { value: 'qwen-audio-3.1-asr-flash-filetrans' } });
    fireEvent.click(screen.getByRole('button', { name: /保\s*存/ }));

    expect(save).toHaveBeenCalledTimes(1);
    expect(save.mock.calls[0]?.[0].model).toBe('qwen-audio-3.1-asr-flash-filetrans');
  });

  it('拉取模型列表时把编辑态 id、地址和草稿 Key 传给后端', async () => {
    pane('asr_cloud', {
      adding: false,
      editing: {
        id: 'cfg-1',
        form: {
          name: '已有配置',
          base_url: 'https://ws.cn-beijing.maas.aliyuncs.com/api/v1',
          api_key: '',
          model: 'qwen-audio-3.1-asr-flash',
        } satisfies FormState,
      },
    });

    fireEvent.click(screen.getByRole('button', { name: '拉取列表' }));
    await waitFor(() => {
      expect(modelsMock).toHaveBeenCalledTimes(1);
    });
    expect(modelsMock.mock.calls[0]?.[0]).toMatchObject({
      domain: 'asr_cloud',
      id: 'cfg-1',
      base_url: 'https://ws.cn-beijing.maas.aliyuncs.com/api/v1',
      api_key: '',
    });
  });

  it('image 默认使用实测推荐的 qwen3-vl-plus，而不是把旗舰模型当唯一渠道', () => {
    pane('image');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'API 地址' }).value).toBe(
      'https://dashscope.aliyuncs.com/compatible-mode/v1',
    );
    expect(screen.getByRole<HTMLInputElement>('combobox', { name: '模型名' }).value).toBe('qwen3-vl-plus');
  });

  it('music_cloud 不展示连接测试和模型拉取（避免误触计费生成）', () => {
    pane('music_cloud');
    expect(screen.getByLabelText('API 地址')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /测连接/ })).toBeNull();
    expect(screen.queryByRole('button', { name: '拉取列表' })).toBeNull();
  });

  it('编辑旧配置时原样回传，不被新渠道默认值覆盖', () => {
    const save = vi.fn<(form: FormState) => void>();
    const legacy: FormState = {
      name: '旧配置',
      base_url: 'https://api.siliconflow.cn/v1',
      api_key: '',
      model: 'FunAudioLLM/SenseVoiceSmall',
    };
    pane('asr_cloud', { adding: false, editing: { id: 'cfg-1', form: legacy }, save });
    fireEvent.click(screen.getByRole('button', { name: /保\s*存/ }));
    expect(save).toHaveBeenCalledWith(legacy);
  });
});
