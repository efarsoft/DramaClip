// @vitest-environment jsdom
/** 项目旁白选择：没绑卡要说出「跟随全局」到底是谁；绑了解绑回全局，不是「没有声音」。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectVoiceState,
  TtsPreviewResult,
  VoiceBindResult,
  VoiceProfileView,
} from '@dramaclip/protocol';
import { ProjectVoiceSection } from '../ProjectVoiceField';

const api = vi.hoisted(() => ({
  list: vi.fn<() => Promise<VoiceProfileView[]>>(),
  state: vi.fn<(id: string) => Promise<ProjectVoiceState>>(),
  setVoice: vi.fn<(id: string, profileId: string | null) => Promise<VoiceBindResult>>(),
  preview: vi.fn<(engine: string, voice: string, profileId: string) => Promise<TtsPreviewResult>>(),
}));

vi.mock('../../../services/client', () => ({
  voiceApi: {
    list: () => api.list(),
    projectState: (id: string) => api.state(id),
    create: vi.fn(),
    update: vi.fn(),
    archive: vi.fn(),
    extractFromProject: vi.fn(),
  },
  projectApi: { setVoice: (id: string, profileId: string | null) => api.setVoice(id, profileId) },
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
    fingerprint: 'b'.repeat(64),
    lang: 'zh',
    derived_from: null,
    source: 'auto',
    qc: { duration_s: 9.1, grade: 'good', usable: true, reason: '' },
    sample_path: '',
    volatile: false,
    created_at: 5,
    archived_at: null,
    usable: true,
    referenced_by: 1,
    is_builtin: false,
    origin_note: '',
    ...extra,
  };
}

function state(extra: Partial<ProjectVoiceState> = {}): ProjectVoiceState {
  return {
    project_id: 'p1',
    voice_profile_id: '',
    name: '',
    engine: 'edge',
    inherited: true,
    usable: true,
    effective_voice: 'zh-CN-XiaoxiaoNeural',
    problem: '',
    ...extra,
  };
}

function show(): void {
  render(
    <AntdApp>
      <ProjectVoiceSection projectId="p1" />
    </AntdApp>,
  );
}

beforeEach(() => {
  api.list.mockResolvedValue([card()]);
});

/** jsdom 缺 ResizeObserver（antd Popconfirm 浮层要用）：环境假象，不是被测判据。 */
beforeAll(() => {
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

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('ProjectVoiceSection · 现状', () => {
  it('没绑卡时括号里写实际生效的声音，不是空白', async () => {
    api.state.mockResolvedValue(state());
    show();
    expect(await screen.findByText('跟随全局（当前：zh-CN-XiaoxiaoNeural）')).toBeTruthy();
  });

  it('绑了卡就写卡名与引擎，并给试听与解绑', async () => {
    api.state.mockResolvedValue(
      state({
        voice_profile_id: 'vp_1',
        name: '林晚',
        engine: 'audiocpp',
        inherited: false,
        effective_voice: '林晚',
      }),
    );
    show();
    expect(await screen.findByText('林晚 · 参考音色（可克隆） · 本地配音')).toBeTruthy();
    expect(screen.getByText('试听')).toBeTruthy();
    expect(screen.getByText(/解\s*绑/)).toBeTruthy();
  });

  it('解析链拒绝时把原因摆出来，不显成可用', async () => {
    api.state.mockResolvedValue(
      state({
        voice_profile_id: 'vp_1',
        name: '林晚',
        inherited: false,
        usable: false,
        problem: '音色「林晚」已归档，请重新挑一个',
      }),
    );
    show();
    expect(await screen.findByText(/现在出片会失败：音色「林晚」已归档/)).toBeTruthy();
  });

  it('读不出当前旁白时报错并保留重试口径（不是空白一行）', async () => {
    api.state.mockRejectedValue(new Error('[-32101] 项目不存在'));
    show();
    expect(await screen.findByText(/读不出当前旁白/)).toBeTruthy();
  });
});

describe('ProjectVoiceSection · 解绑', () => {
  it('解绑传 null（回到全局），不是传空卡 id', async () => {
    api.state.mockResolvedValue(
      state({ voice_profile_id: 'vp_1', name: '林晚', inherited: false, effective_voice: '林晚' }),
    );
    api.setVoice.mockResolvedValue({ project_id: 'p1', voice_profile_id: '', name: '' });
    show();
    fireEvent.click(await screen.findByText(/解\s*绑/));
    // 触发按钮与浮层确认按钮同名：确认键在浮层里，取最后一个
    const confirm = (await screen.findAllByRole('button', { name: /解\s*绑/ })).at(-1);
    if (confirm === undefined) throw new Error('没找到浮层里的解绑确认');
    fireEvent.click(confirm);
    await waitFor(() => {
      expect(api.setVoice).toHaveBeenCalledWith('p1', null);
    });
  });
});
