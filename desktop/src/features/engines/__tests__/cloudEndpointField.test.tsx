// @vitest-environment jsdom
/**
 * 接口地址这个框只该出现在真消费它的域：asr_cloud 的地址是端点形态开关
 * （留空或百炼业务空间地址=百炼原生端点，其余=标准 OpenAI 音频转写）；
 * tts_cloud 同理。地址不再是死控件，界面/后端口径保持一致。
 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { CloudConfigsPane } from '../CloudDomainUI';
import type { FormState } from '../CloudConfigModal';
import type { EngineConfigActions } from '../useEngineConfigs';

vi.mock('../../../services/client', () => ({
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: [] })),
    create: vi.fn(() => Promise.resolve({})),
    update: vi.fn(() => Promise.resolve({})),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    enable: vi.fn(() => Promise.resolve({})),
    enableLocal: vi.fn(() => Promise.resolve({ ok: true })),
    test: vi.fn(() => Promise.resolve({ ok: true, latency_s: 0.1, error: null })),
  },
}));

/**
 * jsdom 缺 matchMedia 与 ResizeObserver（antd 断点与浮层定位要用），
 * 都是环境假象，不是被测判据。
 */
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
      // 尺寸变化由真浏览器管
    }

    unobserve(): void {
      // 同上
    }

    disconnect(): void {
      // 同上
    }
  }
  globalThis.ResizeObserver = NoResizeObserver;
});

const noop = (): void => {
  // 只验弹窗交回什么，落库由 actions 负责
};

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

describe('云端配置弹窗的接口地址字段', () => {
  afterEach(cleanup);

  it('asr_cloud 给接口地址框：留空=百炼固定端点，填了=兼容端点', () => {
    pane('asr_cloud');
    expect(screen.getByRole('textbox', { name: 'API 地址' })).toBeTruthy();
    expect(screen.getByRole('button', { name: /接口地址/ })).toBeTruthy();
    expect(screen.getByText('云端配置（服务商固定端点）')).toBeTruthy();
    expect(screen.getByLabelText('模型名')).toBeTruthy();
  });

  it('ASR 新增自动选中首个 ASR 预设，模型不再是 LLM 的 qwen-plus 占位', () => {
    pane('asr_cloud');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '名称' }).value)
      .toBe('阿里百炼 Qwen-Audio 3.1 ASR（默认·说话人分离）');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '模型名' }).value)
      .toBe('qwen-audio-3.1-asr-flash');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'API 地址' }).value)
      .toBe('');
  });

  it('ASR 切到兼容端点预设时，地址与模型一起填，名称跟着换', () => {
    pane('asr_cloud');
    fireEvent.mouseDown(screen.getByRole('combobox'));
    fireEvent.click(screen.getByText('Groq Whisper Large V3 Turbo（兼容端点·字级时间戳）'));
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '名称' }).value)
      .toBe('Groq Whisper Large V3 Turbo（兼容端点·字级时间戳）');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'API 地址' }).value)
      .toBe('https://api.groq.com/openai/v1');
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '模型名' }).value)
      .toBe('whisper-large-v3-turbo');
    expect(screen.getByText('端点配置（OpenAI 兼容）')).toBeTruthy();
  });

  it('切换 TTS 服务商时，自动填入的名称跟着换，不再留着上一家的名字', () => {
    pane('tts_cloud');
    fireEvent.mouseDown(screen.getByRole('combobox'));
    fireEvent.click(screen.getByText('阿里百炼 Qwen-Audio TTS Flash（新代）'));
    expect(screen.getByRole<HTMLInputElement>('textbox', { name: '名称' }).value)
      .toBe('阿里百炼 Qwen-Audio TTS Flash（新代）');
  });

  it('tts_cloud 给接口地址框：地址是端点形态开关（留空=百炼，填了=兼容端点）', () => {
    pane('tts_cloud');
    expect(screen.getByLabelText('API 地址')).toBeTruthy();
  });

  it('OpenAI 兼容端点的域照旧给（image 真消费这个值）', () => {
    pane('image');
    expect(screen.getByLabelText('API 地址')).toBeTruthy();
  });

  it('music_cloud 给 Workspace 地址框，但不放「测连接」——真测就是生成一首计费', () => {
    pane('music_cloud');
    expect(screen.getByLabelText('API 地址')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /测连接/ })).toBeNull();
  });

  it('旧行里存着的地址照原样回送：地址已是形态开关，不能再强制清空', () => {
    const save = vi.fn();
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
