// @vitest-environment jsdom
/**
 * `/engines/:tab` 深链 = 选 tab（§10.4 修订版）。
 * 附录 B① 的纪律原样继承：解析必须覆盖 prompts，认不出的路径回落总览、不得白屏。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { EnginesPage } from '../EnginesPage';
import { useUiStore } from '../../../stores/ui';
import { model } from './fixtures';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  verify: vi.fn(),
  importRecords: vi.fn(),
  rpc: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  // useEnginesData 订阅 sizes_ready 推送：桩给一个立即退订的空订阅
  onServiceEvent: vi.fn(() => () => undefined),
  modelsApi: {
    list: api.list,
    verify: api.verify,
    importRecords: api.importRecords,
    forgetImport: vi.fn(() => Promise.resolve({ ok: true })),
    inspectImport: vi.fn(),
    commitImport: vi.fn(),
    remove: vi.fn(() => Promise.resolve({ ok: true })),
    download: vi.fn(() => Promise.resolve({ job_id: 'j' })),
  },
  localRuntimeApi: {
    status: vi.fn(() =>
      Promise.resolve({
        installed: true, dir: '', torch_variant: 'cuda',
        groups: { indextts: true, funasr: true, kokoro: true, torch: true },
      }),
    ),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-local' })),
  },
  audiocppRuntimeApi: {
    status: vi.fn(() => Promise.resolve({ installed: true, dir: '', torch_variant: 'cpu', groups: {} })),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-audiocpp' })),
  },
  jobsApi: { get: vi.fn() },
  enginesApi: {
    selftest: vi.fn(() => Promise.resolve({ ok: true })),
    selftestResults: vi.fn(() => Promise.resolve({})),
  },
  engineConfigsApi: {
    list: vi.fn(() => Promise.resolve({ configs: [] })),
    create: vi.fn(),
    update: vi.fn(),
    enable: vi.fn(),
    remove: vi.fn(),
    test: vi.fn(),
  },
  promptsApi: {
    list: vi.fn(() => Promise.resolve({ prompts: [] })),
    save: vi.fn(),
    reset: vi.fn(),
  },
  bgmApi: { runtimeStatus: vi.fn(() => Promise.resolve({ installed: true, dir: '', torch_variant: 'cpu' })) },
  llamaRuntimeApi: {
    status: vi.fn(() => Promise.resolve({ installed: true, exe: '', tag: '', variant: 'cpu', files: [] })),
    install: vi.fn(() => Promise.resolve({ job_id: 'j-llama' })),
  },
  ttsApi: { preview: vi.fn() },
  runtimeApi: { status: vi.fn(() => Promise.resolve({ installed: true })), install: vi.fn() },
  // 本机运行条件卡走 system.recheck 一次聚合（A0-4）——只给 health 会让组件挂载即抛。
  systemApi: {
    health: vi.fn(() => Promise.resolve({})),
    recheck: vi.fn(() =>
      Promise.resolve({
        health: {
          status: 'ok',
          uptime_s: 0,
          ffmpeg_version: 'n/a',
          disk_free_gb: 100,
          ram_total_gb: 32,
          ram_free_gb: 16,
          models_ok: true,
        },
        cuda: null,
        local_runtime: null,
      }),
    ),
  },
  mediaUrl: (path: string) => `dramaclip://local/${path}`,
  pickFolder: vi.fn(),
  revealInFolder: vi.fn(() => Promise.resolve({})),
  rpc: api.rpc,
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
      // 浮层尺寸由真浏览器观察，这里什么都不必做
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

function page(entry: string): void {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AntdApp>
        <EnginesPage />
      </AntdApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useUiStore.setState({ serviceState: 'ready' });
  api.list.mockResolvedValue([model({ kind: 'asr', model_id: 'faster-whisper-small', engine: 'faster_whisper' })]);
  api.verify.mockResolvedValue([]);
  api.importRecords.mockResolvedValue({ records: [], error: '' });
  api.rpc.mockImplementation((method: string) => Promise.resolve(method === 'settings.get' ? {} : { ok: true }));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('/engines/:tab 深链选 tab', () => {
  it('默认落总览：开工就绪度 + 模型资产都在', async () => {
    page('/engines');

    expect(await screen.findByText('开工就绪度')).toBeTruthy();
    expect(screen.getByText('模型资产')).toBeTruthy();
    // 口径按改版稿常显在标题旁，不再收进 info 浮层
    expect(screen.getByText(/按落盘真实字节统计/)).toBeTruthy();
    // 配乐是可选能力：总览不能因为没装本地 ACE-Step 就把它标成红格待处理。
    // 改版后徽章与说明分成两个节点。
    expect(screen.getAllByText('可选').length).toBeGreaterThan(0);
    expect(screen.getByText(/本地 ACE-Step 或云端 Fun-Music/)).toBeTruthy();
  });

  it('左栏保留各能力域，文案模型是引擎原生 tab（不再埋在文案中心）', async () => {
    page('/engines');
    await screen.findByText('开工就绪度');
    expect(screen.getByRole('button', { name: /message 文案模型\s*LLM/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /audio 语音识别 ASR/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /play-circle 配乐 BGM/ })).toBeTruthy();
  });

  it('llm 深链直接落文案模型端点配置页', async () => {
    page('/engines/llm');
    // 统一云端端点模板：空态也有「添加配置」入口；本地模型说明卡保留。
    expect(await screen.findByRole('button', { name: /添加配置/ })).toBeTruthy();
    expect(screen.getByText('本地大模型')).toBeTruthy();
  });

  it('runtime 深链落统一运行环境页，语音与视觉运行时同屏治理', async () => {
    page('/engines/runtime');
    expect(await screen.findByText('基础运行环境')).toBeTruthy();
    expect(screen.getByText('视觉推理运行时')).toBeTruthy();
    expect(screen.getByText('语音运行时')).toBeTruthy();
    expect(screen.queryByText('配乐运行环境')).toBeNull();
    expect(screen.queryByText('开工就绪度')).toBeNull();
  });

  it('认不出的路径回落总览，不白屏', async () => {
    page('/engines/nope');

    expect(await screen.findByText('开工就绪度')).toBeTruthy();
  });

  it('左栏点「语音识别 ASR」切到域 tab', async () => {
    page('/engines');
    await screen.findByText('开工就绪度');

    fireEvent.click(screen.getByRole('button', { name: /audio 语音识别 ASR/ }));

    expect(await screen.findByText('资产库')).toBeTruthy();
    expect(screen.queryByText('开工就绪度')).toBeNull();
  });
});
