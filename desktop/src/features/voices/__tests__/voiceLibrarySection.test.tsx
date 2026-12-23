// @vitest-environment jsdom
/** 引擎页音色库分区：空态/错误态/卡片三种形态，动作真的发到 RPC 上。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectVoiceState,
  TtsPreviewResult,
  VoiceBindResult,
  VoiceProfileView,
} from '@dramaclip/protocol';
import { useUiStore } from '../../../stores/ui';
import { VoiceLibrarySection } from '../VoiceLibrarySection';
import type { VoiceLibrary } from '../useVoiceLibrary';

const api = vi.hoisted(() => ({
  list: vi.fn<() => Promise<VoiceProfileView[]>>(),
  create: vi.fn<(params: unknown) => Promise<VoiceProfileView>>(),
  update: vi.fn<(id: string, patch: unknown) => Promise<VoiceProfileView>>(),
  archive: vi.fn<(id: string) => Promise<VoiceProfileView>>(),
  extract: vi.fn<(id: string) => Promise<VoiceProfileView>>(),
  state: vi.fn<(id: string) => Promise<ProjectVoiceState>>(),
  setVoice: vi.fn<(id: string, profileId: string | null) => Promise<VoiceBindResult>>(),
  projectList: vi.fn<() => Promise<{ id: string; name: string }[]>>(),
  preview: vi.fn<(engine: string, voice: string, profileId: string) => Promise<TtsPreviewResult>>(),
}));

vi.mock('../../../services/client', () => ({
  voiceApi: {
    list: () => api.list(),
    create: (params: unknown) => api.create(params),
    update: (id: string, patch: unknown) => api.update(id, patch),
    archive: (id: string) => api.archive(id),
    extractFromProject: (id: string) => api.extract(id),
    projectState: (id: string) => api.state(id),
  },
  projectApi: {
    setVoice: (id: string, profileId: string | null) => api.setVoice(id, profileId),
    list: () => api.projectList(),
  },
  ttsApi: { preview: (engine: string, voice: string, profileId: string) => api.preview(engine, voice, profileId) },
  mediaUrl: (path: string): string => `dramaclip://local/${path}`,
}));

function card(extra: Partial<VoiceProfileView> = {}): VoiceProfileView {
  return {
    id: 'vp_1',
    name: '林晚',
    engine: 'audiocpp',
    kind: 'reference',
    payload: 'voices/vp_1/seed.wav',
    fingerprint: 'a'.repeat(64),
    lang: 'zh',
    derived_from: null,
    source: 'auto',
    qc: { duration_s: 12.4, grade: 'good', usable: true, reason: '' },
    sample_path: '',
    volatile: false,
    created_at: 10,
    archived_at: null,
    usable: true,
    referenced_by: 0,
    is_builtin: false,
    origin_note: '',
    ...extra,
  };
}

/** 直接给一份「读完了」的 library：分区只负责渲染与派发，不该重复测 hook 的读取。 */
function library(extra: Partial<VoiceLibrary> = {}): VoiceLibrary {
  return {
    items: [],
    error: '',
    failed: '',
    cardErrors: {},
    busy: '',
    reload: vi.fn(() => Promise.resolve()),
    extract: vi.fn(() => Promise.resolve(null)),
    importReference: vi.fn(() => Promise.resolve()),
    rename: vi.fn(() => Promise.resolve()),
    archive: vi.fn(() => Promise.resolve()),
    bind: vi.fn(() => Promise.resolve()),
    preview: vi.fn(() => Promise.resolve()),
    ...extra,
  };
}

function show(overrides: { engine?: string; lib?: VoiceLibrary } = {}): VoiceLibrary {
  const lib = overrides.lib ?? library();
  render(
    <AntdApp>
      <VoiceLibrarySection library={lib} engine={overrides.engine ?? 'audiocpp'} />
    </AntdApp>,
  );
  return lib;
}

beforeEach(() => {
  useUiStore.setState({ currentProjectId: 'p1' });
  api.projectList.mockResolvedValue([]);
  api.state.mockResolvedValue({ voice_profile_id: '' } as ProjectVoiceState);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

/** 分区头上那枚「从本剧提取」：空态里还有一枚「从本剧提取一个」，按文案精确取。 */
function headerExtract(): HTMLElement {
  const found = screen
    .getAllByRole('button', { name: /从\s*本剧提取/ })
    .find((element) => element.textContent.replace(/\s/g, '') === '从本剧提取');
  if (found === undefined) throw new Error('没找到分区头上的「从本剧提取」');
  return found;
}

describe('VoiceLibrarySection · 三种形态', () => {
  it('一张卡都没有时给空态与一句「从本剧提取」的 primary，不留空白区', () => {
    show();
    expect(screen.getByText('还没有音色')).toBeTruthy();
    expect(screen.getByRole('button', { name: /从本剧提取一个/ })).toBeTruthy();
  });

  it('读不出来时报原因并给重试，不把错误画成空列表', () => {
    show({ lib: library({ error: '[-32000] 命令执行失败' }) });
    expect(screen.getByText(/音色库读不出来/)).toBeTruthy();
    expect(screen.getByText(/重\s*试/)).toBeTruthy();
  });

  it('还没读到时报「读取中」，不提前宣布没有音色', () => {
    show({ lib: library({ items: null }) });
    expect(screen.getByText('读取中…')).toBeTruthy();
  });

  it('行内用副标题与右侧来源列分别表达质量、来路和时长，并显示徽章', () => {
    show({ lib: library({ items: [card()] }) });
    expect(screen.getByText('干净参考音 · 可克隆')).toBeTruthy();
    expect(screen.getByText('本剧提取 · 可克隆')).toBeTruthy();
    expect(screen.getByText('样本 12.4s')).toBeTruthy();
    expect(screen.getByText('可用')).toBeTruthy();
    expect(screen.getByTestId('voice-card-vp_1')).toBeTruthy();
  });

  it('内置行许可长串收进详情抽屉，主行只留模型自带与样本时长', async () => {
    show({
      engine: 'audiocpp',
      lib: library({
        items: [
          card({
            engine: 'audiocpp',
            kind: 'preset.local',
            source: 'builtin',
            is_builtin: true,
            origin_note: 'Kokoro-82M-GGUF · Apache-2.0 · 直用（模型自带音色）',
          }),
        ],
      }),
    });
    expect(screen.getAllByText('模型固定音色（Kokoro 82M）').length).toBeGreaterThan(0);
    expect(screen.getByText('Kokoro 82M 固定音色 · 不支持克隆')).toBeTruthy();
    expect(screen.getByText('Kokoro 82M 模型固定 · 不参与克隆')).toBeTruthy();
    expect(screen.getByText('样本 12.4s')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '详情' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('模型固定音色（Kokoro 82M，不支持克隆）')).toBeTruthy();
    expect(within(dialog).getByText('Kokoro 82M（kokoro_tts）')).toBeTruthy();
    expect(within(dialog).getByText(/Apache-2.0/)).toBeTruthy();
    expect(within(dialog).getByText(/engine=audiocpp/)).toBeTruthy();
  });

  it('引擎对不上时把原因常驻在卡上，而不是只做悬停提示', () => {
    show({ engine: 'edge', lib: library({ items: [card()] }) });
    expect(screen.getByText(/这张卡属于 本地配音/)).toBeTruthy();
  });
});

describe('VoiceLibrarySection · 动作派发', () => {
  it('「用于本剧」绑到当前项目', async () => {
    const lib = show({ lib: library({ items: [card()] }) });
    fireEvent.click(screen.getByRole('button', { name: '用于本剧' }));
    await waitFor(() => {
      expect(lib.bind).toHaveBeenCalledWith('p1', 'vp_1');
    });
  });

  it('没打开项目时「从本剧提取」不可点，也不发请求', () => {
    useUiStore.setState({ currentProjectId: null });
    const lib = show();
    const extract = headerExtract();
    expect(extract.hasAttribute('disabled')).toBe(true);
    fireEvent.click(extract);
    expect(lib.extract).not.toHaveBeenCalled();
  });

  it('「从本剧提取」点了带当前项目 id 去提取', async () => {
    const lib = show();
    fireEvent.click(headerExtract());
    await waitFor(() => {
      expect(lib.extract).toHaveBeenCalledWith('p1');
    });
  });

  it('改名收在详情抽屉里：提交后带新名字调用（不传音频参数）', async () => {
    const lib = show({ lib: library({ items: [card()] }) });
    fireEvent.click(screen.getByRole('button', { name: '详情' }));
    await screen.findByRole('dialog');
    fireEvent.click(screen.getByRole('button', { name: '改名' }));
    const dialogs = await screen.findAllByRole('dialog');
    const renameDialog = dialogs[dialogs.length - 1];
    if (!renameDialog) throw new Error('改名弹窗未打开');
    const input = within(renameDialog).getByRole('textbox');
    fireEvent.change(input, { target: { value: '林晚·温柔' } });
    fireEvent.click(within(renameDialog).getByRole('button', { name: /保\s*存/ }));
    await waitFor(() => {
      expect(lib.rename).toHaveBeenCalledWith('vp_1', '林晚·温柔');
    });
  });

  it('试听错误只显示在对应那张卡上，不广播到整屏', () => {
    show({
      lib: library({
        items: [card({ id: 'vp_1' }), card({ id: 'vp_2', name: '林二' })],
        cardErrors: { vp_1: '合成失败：配音引擎未就绪' },
      }),
    });
    expect(screen.getByTestId('voice-error-vp_1').textContent).toContain('合成失败');
    expect(screen.queryByTestId('voice-error-vp_2')).toBeNull();
  });

  it('没打开剧时点「选用到剧集」，选剧后绑定并把该剧设为当前剧', async () => {
    useUiStore.setState({ currentProjectId: null });
    api.projectList.mockResolvedValue([{ id: 'p9', name: '深夜食堂' }]);
    const lib = show({ lib: library({ items: [card()] }) });

    fireEvent.click(screen.getByRole('button', { name: '选用到剧集' }));
    fireEvent.click(await screen.findByRole('button', { name: '深夜食堂' }));

    await waitFor(() => {
      expect(lib.bind).toHaveBeenCalledWith('p9', 'vp_1');
    });
    expect(useUiStore.getState().currentProjectId).toBe('p9');
  });
});
