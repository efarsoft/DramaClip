// @vitest-environment jsdom
/** 分析作业终态 → 项目账重拉：首帧旧终态不补拉，running→completed 才拉，进度抖动/别剧不拉。 */
import { renderHook, act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { useJobsStore } from '../../../stores/jobs';
import { useAnalysisSettleRefresh } from '../useAnalysisSettleRefresh';

function job(id: string, status: JobInfo['status'], extra: Partial<JobInfo> = {}): JobInfo {
  return {
    id,
    type: 'analysis',
    ref_id: 'p1',
    status,
    progress: status === 'completed' ? 100 : 30,
    label: null,
    error: null,
    created_at: 0,
    updated_at: 1,
    ...extra,
  };
}

function feed(jobs: JobInfo[], available = true): void {
  act(() => {
    useJobsStore.setState({ jobs, available });
  });
}

beforeEach(() => {
  useJobsStore.setState({ jobs: [], available: false });
});

afterEach(() => {
  vi.clearAllMocks();
});

describe('useAnalysisSettleRefresh', () => {
  it('挂载时任务账里已是终态：只建基线，不与挂载首拉重复', () => {
    const reload = vi.fn();
    feed([job('a1', 'completed', { updated_at: 100 })]);

    renderHook(() => {
      useAnalysisSettleRefresh('p1', reload);
    });

    expect(reload).not.toHaveBeenCalled();
  });

  it('running→completed 重拉一次；之后进度抖动不重复触发', () => {
    const reload = vi.fn();
    renderHook(() => {
      useAnalysisSettleRefresh('p1', reload);
    });

    feed([job('a1', 'running', { updated_at: 1 })]);
    expect(reload).not.toHaveBeenCalled();

    feed([job('a1', 'completed', { updated_at: 2 })]);
    expect(reload).toHaveBeenCalledTimes(1);

    // 终态行的进度字段再跳（轮询快照）也不改变终态签名。
    feed([job('a1', 'completed', { updated_at: 2, progress: 99 })]);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('失败终态触发；别的项目与非分析作业不触发本剧刷新', () => {
    const reload = vi.fn();
    renderHook(() => {
      useAnalysisSettleRefresh('p1', reload);
    });

    feed([]); // 首次拿到任务账，建立空基线
    feed([job('f1', 'failed', { updated_at: 5 })]);
    expect(reload).toHaveBeenCalledTimes(1);

    feed([
      job('f1', 'failed', { updated_at: 5 }),
      job('other', 'completed', { ref_id: 'p2', updated_at: 6 }),
      job('narr', 'completed', { type: 'narration', updated_at: 7 }),
    ]);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('切换项目后以新项目现有终态重建基线，不补拉也不被旧项目后续变化带动', () => {
    const reload = vi.fn();
    feed([
      job('a1', 'completed', { ref_id: 'p1', updated_at: 100 }),
      job('b1', 'completed', { ref_id: 'p2', updated_at: 101 }),
    ]);
    const { rerender } = renderHook(
      ({ pid }) => {
        useAnalysisSettleRefresh(pid, reload);
      },
      { initialProps: { pid: 'p1' } },
    );
    expect(reload).not.toHaveBeenCalled();

    rerender({ pid: 'p2' });
    // p2 终态在切换前已在任务账里：换剧只重建基线，不补拉。
    expect(reload).not.toHaveBeenCalled();

    feed([
      job('a1', 'completed', { ref_id: 'p1', updated_at: 100 }),
      job('a2', 'completed', { ref_id: 'p1', updated_at: 102 }),
      job('b1', 'completed', { ref_id: 'p2', updated_at: 101 }),
    ]);
    // p1 新增终态不改变 p2 签名，不触发 p2 刷新。
    expect(reload).not.toHaveBeenCalled();
  });
});
