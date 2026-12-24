// @vitest-environment jsdom
/**
 * 剧空间五段式工作区：概览 / 素材分析 / 规划生成 / 审查方案 / 成片。
 * 面板保活切换，旧 focus query 继续可打开对应 Tab；不再用长滚动锚点和 scrollspy。
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo, Project } from '@dramaclip/protocol';
import { useJobsStore } from '../../../stores/jobs';
import { DramaShell } from '../DramaShell';

const projectGet = vi.hoisted(() => vi.fn());
const listWorks = vi.hoisted(() => vi.fn());

vi.mock('../../../services/client', () => ({
  projectApi: {
    get: (id: string): unknown => projectGet(id),
    list: vi.fn(() => Promise.resolve([])),
  },
  listWorks: (limit?: number): unknown => listWorks(limit),
  exportApi: { list: vi.fn(() => Promise.resolve([])) },
  narrationApi: { listPlans: vi.fn(() => Promise.resolve([])) },
}));

vi.mock('../../overview/OverviewBlock', () => ({
  OverviewBlock: ({ projectId }: { projectId: string }) => (
    <div data-testid="overview-block">概览内容 {projectId}</div>
  ),
}));

vi.mock('../../analysis/WorkbenchPage', () => ({
  WorkbenchPage: () => <div data-testid="analysis-block">分析内容</div>,
}));

vi.mock('../../narration/ProductionPage', () => ({
  ProductionPage: () => <div data-testid="produce-block">规划与成片内容</div>,
}));

vi.mock('../../autopilot/AutopilotBarHost', () => ({
  AutopilotBarHost: () => null,
}));

function project(over: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    name: '测试剧',
    root_path: 'D:\\剧',
    created_at: 0,
    episode_count: 6,
    episodes: [],
    ...over,
  } as Project;
}

function job(id: string, type: JobInfo['type'], status: JobInfo['status'], progress = 0): JobInfo {
  return { id, type, ref_id: 'p1', status, progress, created_at: 0, updated_at: 0 };
}

function setJobs(jobs: JobInfo[]): void {
  useJobsStore.setState({ jobs, available: true, drawerOpen: false });
}

function renderAt(initialEntry: string): void {
  render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route
          path="/drama/:projectId"
          element={(
            <DramaShell
              overview={<div data-testid="overview-block">概览内容</div>}
              analysis={<div data-testid="analysis-block">分析内容</div>}
              produce={<div data-testid="produce-block">生产内容</div>}
            />
          )}
        />
      </Routes>
    </MemoryRouter>,
  );
}

const TAB_LABELS = ['概览', '素材分析', '规划生成', '审查方案', '成片'];

describe('DramaShell 五段导航', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    projectGet.mockResolvedValue({ project: project() });
    listWorks.mockResolvedValue([]);
    setJobs([]);
  });

  afterEach(() => {
    cleanup();
  });

  it('默认进入概览：五个 Tab、概览面板可见，其余面板保活但隐藏', async () => {
    renderAt('/drama/p1');

    for (const label of TAB_LABELS) {
      expect(await screen.findByRole('link', { name: new RegExp(label) })).toBeTruthy();
    }
    expect(screen.getByRole('heading', { name: '测试剧' })).toBeTruthy();
    expect(screen.getByText(/已分析/)).toBeTruthy();
    expect(screen.getByText('0/6')).toBeTruthy();
    expect(screen.getByRole('link', { name: /概览/ }).getAttribute('href')).toBe('/drama/p1?focus=overview');
    expect(screen.getByRole('link', { name: /素材分析/ }).getAttribute('href')).toBe('/drama/p1?focus=analysis');
    expect(screen.getByRole('link', { name: /规划生成/ }).getAttribute('href')).toBe('/drama/p1?focus=planning');
    expect(screen.getByRole('link', { name: /审查方案/ }).getAttribute('href')).toBe('/drama/p1?focus=review');
    expect(screen.getByRole('link', { name: /成片/ }).getAttribute('href')).toBe('/drama/p1?focus=export');

    await waitFor(() => {
      expect(screen.getByTestId('drama-panel-overview').hidden).toBe(false);
    });
    expect(screen.getByTestId('drama-panel-analysis').hidden).toBe(true);
    expect(screen.getByTestId('drama-panel-produce').hidden).toBe(true);
    expect(screen.getByTestId('overview-block')).toBeTruthy();
    expect(screen.getByTestId('analysis-block')).toBeTruthy();
    expect(screen.getByTestId('produce-block')).toBeTruthy();
  });

  it('focus=analysis 打开素材分析面板，并显示运行中阶段进度', async () => {
    setJobs([job('j1', 'analysis', 'running', 40)]);
    renderAt('/drama/p1?focus=analysis');

    await waitFor(() => {
      expect(screen.getByTestId('drama-panel-analysis').hidden).toBe(false);
    });
    expect(screen.getByTestId('drama-panel-overview').hidden).toBe(true);
    expect(screen.getByRole('link', { name: /素材分析.*40%/ }).getAttribute('aria-current')).toBe('step');
  });

  it.each([
    ['planning', '规划生成'],
    ['review', '审查方案'],
    ['export', '成片'],
  ])('focus=%s 打开生产面板并高亮 %s', async (focus, label) => {
    renderAt(`/drama/p1?focus=${focus}`);

    await waitFor(() => {
      expect(screen.getByTestId('drama-panel-produce').hidden).toBe(false);
    });
    expect(screen.getByTestId('drama-panel-overview').hidden).toBe(true);
    expect(screen.getByTestId('drama-panel-analysis').hidden).toBe(true);
    expect(screen.getByRole('link', { name: new RegExp(label) }).getAttribute('aria-current')).toBe('step');
  });

  it('失败阶段在 Tab 下方显示卡点文案，不依赖长页面滚动位置', async () => {
    setJobs([job('j-fail', 'analysis', 'failed')]);
    renderAt('/drama/p1?focus=analysis');

    await waitFor(() => {
      expect(screen.getByText(/卡在分析/)).toBeTruthy();
    });
    expect(screen.getByRole('link', { name: /素材分析/ }).getAttribute('aria-current')).toBe('step');
  });

  it('项目读取失败时显示警告，但不把工作区伪装成已加载', async () => {
    projectGet.mockRejectedValue(new Error('no such project'));
    renderAt('/drama/missing');

    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /素材分析/ })).toBeNull();
    expect(screen.getByTestId('drama-panel-overview').hidden).toBe(false);
  });
});
