// @vitest-environment jsdom
/** 概览块渲染：五块都在、代称不加粗、未配置不给假按钮。 */
import { App as AntdApp } from 'antd';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OverviewNarrative, ProjectOverview } from '@dramaclip/protocol';
import { OverviewBlock } from '../OverviewBlock';

const overviewApi = vi.fn<(projectId: string) => Promise<ProjectOverview>>();
const narrativeApi = vi.fn<(projectId: string, force?: boolean) => Promise<OverviewNarrative>>();
const listPlansApi = vi.fn(() => Promise.resolve([]));
const listExportsApi = vi.fn(() => Promise.resolve([]));

vi.mock('../../../services/client', () => ({
  projectApi: {
    overview: (projectId: string) => overviewApi(projectId),
    overviewNarrative: (projectId: string, force?: boolean) => narrativeApi(projectId, force),
  },
  narrationApi: {
    listPlans: () => listPlansApi(),
  },
  exportApi: {
    list: () => listExportsApi(),
  },
}));

function narrative(extra: Partial<OverviewNarrative> = {}): OverviewNarrative {
  return {
    state: 'ready',
    logline: null,
    throughline: null,
    basis_episodes: [],
    stale: null,
    failure: null,
    at: null,
    ...extra,
  };
}

function overview(extra: Partial<ProjectOverview> = {}): ProjectOverview {
  return {
    project: {
      id: 'p1',
      name: '测试剧',
      source_path: 'D:/x',
      status: 'created',
      created_at: 0,
      episode_count: 10,
      analyzed_count: 6,
      settings: {},
    },
    analyzed_numbers: [1, 2, 3, 4, 5, 6],
    pending_episodes: [7, 8, 9, 10],
    genre: '逆袭',
    bible: {
      present: true,
      stale: false,
      payload: {
        title: '测试剧',
        logline: null,
        throughline: null,
        model: 'v1',
        analyzed_episodes: 6,
        total_episodes: 10,
        characters: [
          {
            canonical: '石头',
            named: true,
            labels: [],
            episodes: [1, 2, 3],
            seconds: 88,
            first_seen: null,
            evidence: [],
          },
          {
            canonical: '角色A（第3集）',
            named: false,
            labels: [],
            episodes: [3],
            seconds: 20,
            first_seen: null,
            evidence: [],
          },
        ],
        episodes: [],
      },
    },
    narrative: narrative({ state: 'ready', logline: '被退婚的姑娘把摊子支到对家门口', basis_episodes: [1, 2] }),
    next_step: { kind: 'analysis', label: '继续分析第 7 集', reason: '还有 4 集没分析（已分析 6/10）' },
    ...extra,
  };
}

function mount(): void {
  render(
    <MemoryRouter initialEntries={['/drama/p1']}>
      <AntdApp>
        <OverviewBlock projectId="p1" />
      </AntdApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  overviewApi.mockReset();
  narrativeApi.mockReset();
  listPlansApi.mockClear();
  listExportsApi.mockClear();
  listPlansApi.mockResolvedValue([]);
  listExportsApi.mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
});

describe('概览块', () => {
  it('五块都在：一句话 / 关键人物 / 题材 / 进度与缺口 / 下一步', async () => {
    overviewApi.mockResolvedValue(overview());
    mount();
    await waitFor(() => {
      expect(screen.getByText('被退婚的姑娘把摊子支到对家门口')).toBeTruthy();
    });
    expect(screen.getByText('关键人物')).toBeTruthy();
    expect(screen.getByText('石头')).toBeTruthy();
    expect(screen.getByText('题材')).toBeTruthy();
    expect(screen.getByText('逆袭')).toBeTruthy();
    expect(screen.getByText('已分析 6/10 集')).toBeTruthy();
    expect(screen.getByText('还有 4 集没分析：第 7、8、9、10 集')).toBeTruthy();
    expect(screen.getByText('继续分析第 7 集')).toBeTruthy();
    expect(screen.getByText('依据：已分析第 1、2 集')).toBeTruthy();
  });

  it('代称走次要色、不加粗，别让人以为已经认全', async () => {
    overviewApi.mockResolvedValue(overview());
    mount();
    await waitFor(() => {
      expect(screen.getAllByTestId('overview-cast-name')).toHaveLength(2);
    });
    const [named, unnamed] = screen.getAllByTestId('overview-cast-name');
    expect(named?.style.fontWeight).toBe('600');
    expect(unnamed?.style.fontWeight).toBe('400');
    expect(unnamed?.dataset.named).toBe('false');
  });

  it('代称的「未命名」是状态芯片，不是灰字说明', async () => {
    overviewApi.mockResolvedValue(overview());
    mount();
    const chip = await screen.findByText('未命名');
    // 警告软底：字色与底同族，软底不是透明（灰字说明的底会是 none）
    expect(chip.style.background).not.toBe('');
    expect(chip.style.borderRadius).toBe('999px');
    expect(screen.queryByText('未命名 · 2 集')).toBeNull();
  });

  it('LLM 未配置：直说要先配置，不给「生成梗概」', async () => {
    overviewApi.mockResolvedValue(overview({ narrative: narrative({ state: 'unavailable' }) }));
    mount();
    await waitFor(() => {
      expect(screen.getByText(/配好文本模型/)).toBeTruthy();
    });
    expect(screen.queryByText('生成梗概')).toBeNull();
  });

  it('空项目：下一步是「去加素材」，不催分析', async () => {
    overviewApi.mockResolvedValue(
      overview({
        project: {
          id: 'p1',
          name: '空剧',
          source_path: 'D:/x',
          status: 'created',
          created_at: 0,
          episode_count: 0,
          analyzed_count: 0,
        },
        analyzed_numbers: [],
        pending_episodes: [],
        genre: null,
        bible: null,
        narrative: narrative({ state: 'empty' }),
        next_step: { kind: 'intake', label: '去加素材', reason: '这部剧还没有放进素材' },
      }),
    );
    mount();
    await waitFor(() => {
      expect(screen.getByText('去加素材')).toBeTruthy();
    });
    expect(screen.getByText('未判定')).toBeTruthy();
    expect(narrativeApi).not.toHaveBeenCalled();
  });

  it('梗概为空且已分析：后台补一次，不挡首屏', async () => {
    overviewApi.mockResolvedValue(overview({ narrative: narrative({ state: 'empty' }) }));
    narrativeApi.mockResolvedValue(narrative({ state: 'ready', logline: '补出来的梗概' }));
    mount();
    await waitFor(() => {
      expect(narrativeApi).toHaveBeenCalledTimes(1);
    });
    expect(narrativeApi.mock.calls[0]?.[1]).toBe(false);
  });

  it('手动生成失败：不弹「梗概写好了」，原因落到梗概位并给重试', async () => {
    // analyzed_numbers 留空，避免挂载时的后台自动补一次抢先，只测点击路径。
    overviewApi.mockResolvedValue(
      overview({ analyzed_numbers: [], narrative: narrative({ state: 'empty' }) }),
    );
    narrativeApi.mockRejectedValue(new Error('还没有可引用的分析快照'));
    mount();

    fireEvent.click(await screen.findByRole('button', { name: '生成梗概' }));

    expect(await screen.findByText('还没有可引用的分析快照')).toBeTruthy();
    expect(screen.queryByText('梗概写好了')).toBeNull();
    // antd 会给两字按钮自动插空格，可访问名归一为「重 试」，用空白容错匹配。
    expect(await screen.findByRole('button', { name: /重\s*试/ })).toBeTruthy();
  });

  it('手动生成成功：正文更新并提示「梗概写好了」', async () => {
    overviewApi.mockResolvedValue(
      overview({ analyzed_numbers: [], narrative: narrative({ state: 'empty' }) }),
    );
    narrativeApi.mockResolvedValue(narrative({ state: 'ready', logline: '新写好的梗概' }));
    mount();

    fireEvent.click(await screen.findByRole('button', { name: '生成梗概' }));

    expect(await screen.findByText('新写好的梗概')).toBeTruthy();
    expect(await screen.findByText('梗概写好了')).toBeTruthy();
  });
});

it('OCR-only 故事线明确标注为草稿，不冒充完整转写结论', async () => {
  overviewApi.mockResolvedValue(
    overview({
      storylines: {
        state: 'ready',
        items: [
          {
            name: '工地疑云',
            reason: '字幕中反复出现地基与阻拦',
            episodes: [1],
            beats: [],
            climax: null,
            ending: null,
          },
        ],
        basis_episodes: [1],
        dialogue_basis: 'ocr_draft',
        stale: false,
        failure: null,
        at: 1,
      },
    }),
  );
  mount();

  expect(await screen.findByText('工地疑云')).toBeTruthy();
  expect(screen.getByText(/OCR 字幕草稿/)).toBeTruthy();
});
