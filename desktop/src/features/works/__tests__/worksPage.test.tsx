// @vitest-environment jsdom
/**
 * 成品库页（09-10 §4.5 / 卷三图5 / §3.4）：失败态不永久转圈、自检筛选、
 * 徽章三态上屏、批量条量化确认与删除入回收、补测自检开抽屉。
 */
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { SelfCheck, WorkItem } from '@dramaclip/protocol';
import { useJobsStore } from '../../../stores/jobs';
import { useUiStore } from '../../../stores/ui';
import { WorksPage } from '../WorksPage';

const api = vi.hoisted(() => ({
  listWorks: vi.fn(),
  projectList: vi.fn(),
  selfcheck: vi.fn(),
  deleteWork: vi.fn(),
  revealInFolder: vi.fn(),
  pickFolder: vi.fn(),
  copyFiles: vi.fn(),
}));

vi.mock('../../../services/client', () => ({
  listWorks: api.listWorks,
  projectApi: { list: api.projectList },
  exportApi: { selfcheck: api.selfcheck, delete: api.deleteWork },
  subtitleApi: { safeZone: () => Promise.resolve(null) },
  revealInFolder: api.revealInFolder,
  pickFolder: api.pickFolder,
  copyFiles: api.copyFiles,
  mediaUrl: (path: string) => `dramaclip://local/${path}`,
}));

function work(over: Partial<WorkItem> = {}): WorkItem {
  return {
    id: 'w1',
    project_id: 'p1',
    project_name: '替嫁新娘',
    narration_mode: 'full_narration',
    output_path: 'D:/data/outputs/p1/a.mp4',
    duration_s: 134,
    size_bytes: 268435456, // 0.25 GB
    completed_at: 1758600000000,
    narration_plan_id: 'plan1',
    angle: '角度一 · 替身真相',
    episode_ids: ['e1', 'e2'],
    selfcheck: null,
    selfcheck_state: null,
    ...over,
  };
}

const FULL_CHECK: SelfCheck = {
  checked_at: 1758600000000,
  duration: { pass: true, measured_s: 134, budget_s: 134, tolerance_s: 10.7 },
  narration: { pass: true, has_audio: true, expected: 'many', planned_segments: 8 },
  silence: { pass: null },
  freeze: { pass: false, max_freeze_s: 3.2 },
};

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
      // 浮层尺寸由真浏览器观察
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

function page(): void {
  render(
    <MemoryRouter>
      <AntdApp>
        <Routes>
          <Route path="/" element={<WorksPage />} />
          <Route path="/works/:exportId" element={<div>成片详情页</div>} />
        </Routes>
      </AntdApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useUiStore.getState().setServiceState('ready');
  useJobsStore.setState({ drawerOpen: false });
  api.listWorks.mockResolvedValue([]);
  api.projectList.mockResolvedValue([]);
  api.revealInFolder.mockResolvedValue({ ok: true });
  api.deleteWork.mockResolvedValue({ ok: true, trashed: ['D:/data/.trash/x/a.mp4'], missing: [] });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('失败态（意见01：取不到 ≠ 一直在取）', () => {
  it('加载失败原文上屏 + 真重试，不永久转圈', async () => {
    api.listWorks.mockRejectedValue(new Error('管道断开'));
    page();
    expect(await screen.findByText(/成品列表加载失败：管道断开/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /重\s*试/ })).toBeTruthy();
    expect(document.querySelector('.ant-card-loading')).toBeNull();
  });

  it('点重试真重拉：成功后横幅消失、剧分组出现', async () => {
    api.listWorks.mockRejectedValueOnce(new Error('管道断开'));
    page();
    await screen.findByText(/成品列表加载失败/);
    api.listWorks.mockResolvedValue([work()]);
    fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }));
    // 剧名同时出现在剧 Tab 与全部视图的分组头，断言至少一处即可。
    expect((await screen.findAllByText('替嫁新娘')).length).toBeGreaterThan(0);
    expect(screen.queryByText(/成品列表加载失败/)).toBeNull();
  });
});

describe('成品列表行与质检抽屉', () => {
  it('角度拆成金 Tag 与标题，完成时间是绝对钟点', async () => {
    api.listWorks.mockResolvedValue([
      work({ id: 'w1' }),
      work({ id: 'w2', output_path: 'D:/data/outputs/p1/b.mp4' }),
    ]);
    page();
    // 「角度一 · 替身真相」拆成短 Tag + 具体标题，两条各渲染一次。
    expect((await screen.findAllByText('角度一')).length).toBe(2);
    expect(screen.getAllByText('替身真相').length).toBeGreaterThan(0);
    // 行副信息里的完成时间是绝对钟点，不是「昨天」。
    expect(screen.getAllByText(/9\/2[0-9] \d{2}:\d{2}/).length).toBeGreaterThan(0);
  });

  it('异常片汇总胶囊露出第一项红，点开抽屉看四项度量原文', async () => {
    api.listWorks.mockResolvedValue([
      work({ id: 'w1', selfcheck: FULL_CHECK, selfcheck_state: 'failed' }),
    ]);
    page();
    // 列表默认只露一枚汇总胶囊；红片把第一项异常（冻结帧）直接写在胶囊上。
    fireEvent.click(await screen.findByTestId('work-qc-pill'));
    // 抽屉里才铺四项度量原文：绿勾 / 红叉 / 灰「—」三态。
    expect(await screen.findByText('✓ 时长达标')).toBeTruthy();
    expect(screen.getByText('✕ 有长冻结帧')).toBeTruthy();
    expect(screen.getByText('— 静音段未检')).toBeTruthy();
  });

  it('未自检片：汇总胶囊为「未自检」，抽屉四项全灰', async () => {
    api.listWorks.mockResolvedValue([
      work({ id: 'w2', output_path: 'D:/data/outputs/p1/b.mp4', selfcheck: null, selfcheck_state: null }),
    ]);
    page();
    fireEvent.click(await screen.findByTestId('work-qc-pill'));
    expect(await screen.findByText('— 时长未检')).toBeTruthy();
    expect(screen.getByText('— 配音未检')).toBeTruthy();
    expect(screen.getByText('— 静音段未检')).toBeTruthy();
    expect(screen.getByText('— 冻结帧未检')).toBeTruthy();
  });

  it('列表点「预览」统一进入详情页播放，不再弹出盖屏大窗口', async () => {
    api.listWorks.mockResolvedValue([work()]);
    page();
    fireEvent.click(await screen.findByRole('button', { name: '预览' }));
    expect(await screen.findByText('成片详情页')).toBeTruthy();
    expect(document.querySelector('.ant-modal')).toBeNull();
  });

  it('方案已删的卡：行内方案卡按钮禁用（缺席而非假控件）', async () => {
    api.listWorks.mockResolvedValue([work({ narration_plan_id: null, angle: null })]);
    page();
    expect((await screen.findAllByText('替嫁新娘')).length).toBeGreaterThan(0);
    const jump = screen.getByRole('button', { name: /方案卡/ });
    expect((jump as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('自检筛选（#30）', () => {
  it('chips 在前端按状态过滤并计数，不再请求服务端', async () => {
    api.listWorks.mockResolvedValue([
      work({ id: 'w-pass', angle: '通过的角度', selfcheck_state: 'passed' }),
      work({
        id: 'w-fail',
        output_path: 'D:/data/outputs/p1/b.mp4',
        angle: '翻车的角度',
        selfcheck: FULL_CHECK,
        selfcheck_state: 'failed',
      }),
    ]);
    page();
    expect(await screen.findByText('通过的角度')).toBeTruthy();
    expect(screen.getByText('翻车的角度')).toBeTruthy();
    // 一次拉足窗口（500），状态筛选不再走 listWorks(limit, state)。
    expect(api.listWorks).toHaveBeenLastCalledWith(500);
    const callsAfterLoad = api.listWorks.mock.calls.length;

    // chip 文案带计数（「自检通过 1」），与行内同名汇总胶囊区分。
    fireEvent.click(screen.getByRole('button', { name: /自检通过\s*1/ }));
    expect(await screen.findByText('通过的角度')).toBeTruthy();
    await vi.waitFor(() => {
      expect(screen.queryByText('翻车的角度')).toBeNull();
    });
    expect(api.listWorks.mock.calls.length).toBe(callsAfterLoad);

    fireEvent.click(screen.getByRole('button', { name: /全部\s*2/ }));
    expect(await screen.findByText('翻车的角度')).toBeTruthy();
  });
});

describe('批量条与删除（§3.4 危险操作四规矩）', () => {
  it('勾选两条：量化「已选 2 条 · 共 0.50 GB」，删除走量化确认并逐条 RPC', async () => {
    api.listWorks.mockResolvedValue([
      work({ id: 'w1' }),
      work({ id: 'w2', output_path: 'D:/data/outputs/p1/b.mp4' }),
    ]);
    page();
    expect((await screen.findAllByText('替嫁新娘')).length).toBeGreaterThan(0);
    // 只勾两条成片行（排除表头/组级全选框）。
    const boxes = screen.getAllByLabelText('选择这条成片');
    expect(boxes).toHaveLength(2);
    boxes.forEach((box) => fireEvent.click(box));

    const bar = await screen.findByRole('toolbar', { name: '批量操作条' });
    expect(bar.textContent).toMatch(/已选\s*2\s*条/);
    expect(bar.textContent).toContain('0.50 GB');

    fireEvent.click(within(bar).getByRole('button', { name: /删\s*除/ }));
    // 确认框量化 + 回收站去向说明（可恢复性必须写清）；confirm 的标题与正文各自成节点
    expect((await screen.findAllByText(/删除 2 条成片/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/共 0\.50 GB/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/回收站/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: /移入回收/ }));
    await vi.waitFor(() => {
      expect(api.deleteWork).toHaveBeenCalledTimes(2);
    });
    expect(api.deleteWork).toHaveBeenCalledWith('w1');
  });

  it('复制到：先选目录再复制，取消则不动', async () => {
    api.listWorks.mockResolvedValue([work()]);
    api.pickFolder.mockResolvedValue(null);
    page();
    expect((await screen.findAllByText('替嫁新娘')).length).toBeGreaterThan(0);
    const boxes = screen.getAllByLabelText('选择这条成片');
    expect(boxes).toHaveLength(1);
    boxes.forEach((box) => fireEvent.click(box));
    const bar = await screen.findByRole('toolbar', { name: '批量操作条' });
    fireEvent.click(within(bar).getByRole('button', { name: /复制到/ }));
    await vi.waitFor(() => {
      expect(api.pickFolder).toHaveBeenCalled();
    });
    expect(api.copyFiles).not.toHaveBeenCalled();
  });
});

describe('补测自检', () => {
  it('排入作业即开任务抽屉；无待补测如实说', async () => {
    api.selfcheck.mockResolvedValue({ ok: true, job_id: 'j1', queued: 3 });
    page();
    fireEvent.click(await screen.findByRole('button', { name: /补测自检/ }));
    await vi.waitFor(() => {
      expect(useJobsStore.getState().drawerOpen).toBe(true);
    });

    useJobsStore.setState({ drawerOpen: false });
    api.selfcheck.mockResolvedValue({ ok: true, job_id: null, queued: 0 });
    fireEvent.click(screen.getByRole('button', { name: /补测自检/ }));
    await vi.waitFor(() => {
      expect(api.selfcheck).toHaveBeenCalledTimes(2);
    });
    expect(useJobsStore.getState().drawerOpen).toBe(false);
  });
});
