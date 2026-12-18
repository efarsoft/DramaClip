/** 三统计芯片派生（规格 §4.1）。
 *
 * ETA 是线性外推的量级提示、不是承诺——所以每个退化边界（进度 0、进度 100、
 * 无在跑、elapsed=0、时钟回拨）都要有明确行为，绝不输出 NaN / Infinity / 负数。
 */
import { describe, expect, it } from 'vitest';
import type { JobInfo, WorkItem } from '@dramaclip/protocol';
import { MIN_ETA_PROGRESS, WORKS_SCAN_LIMIT, buildStats, etaLabel, exportQueueStats, type StatsInput } from '../stats';

const NOW = 1_760_000_000_000;
const MINUTE = 60_000;
const DAY = 86_400_000;

function work(id: string, completedAt: number | undefined): WorkItem {
  return {
    id,
    project_id: 'p1',
    project_name: 'A',
    output_path: `/o/${id}.mp4`,
    completed_at: completedAt,
  };
}

function input(over: Partial<StatsInput> = {}): StatsInput {
  return { dramaCount: 0, running: [], serverTimeMs: NOW, works: [], jobsAvailable: true, ...over };
}

describe('etaLabel', () => {
  it('无在跑任务返回空串（视图层据此不渲染那一行）', () => {
    expect(etaLabel([], NOW)).toBe('');
  });

  it('进度低于阈值不外推，直说预计中', () => {
    expect(MIN_ETA_PROGRESS).toBe(5);
    expect(etaLabel([{ id: 'j', progress: 4, createdAtMs: NOW - 10 * MINUTE }], NOW)).toBe('预计中…');
  });

  it('刚入队（elapsed=0）不得输出"预计还需 0 分"这种假精确值', () => {
    expect(etaLabel([{ id: 'j', progress: 50, createdAtMs: NOW }], NOW)).toBe('预计中…');
  });

  it('线性外推：跑了一半、已用 10 分钟 → 还需 10 分钟', () => {
    expect(etaLabel([{ id: 'j', progress: 50, createdAtMs: NOW - 10 * MINUTE }], NOW)).toBe('预计还需 10 分');
  });

  it('多条在跑取最慢的一条', () => {
    const label = etaLabel(
      [
        { id: 'a', progress: 90, createdAtMs: NOW - 10 * MINUTE },
        { id: 'b', progress: 10, createdAtMs: NOW - 10 * MINUTE },
      ],
      NOW,
    );
    expect(label).toBe('预计还需 1 小时 30 分');
  });

  it('混着一条已跑满的残留行不影响其余任务的外推', () => {
    const label = etaLabel(
      [
        { id: 'done', progress: 100, createdAtMs: NOW - 5 * MINUTE },
        { id: 'live', progress: 50, createdAtMs: NOW - 10 * MINUTE },
      ],
      NOW,
    );
    expect(label).toBe('预计还需 10 分');
  });

  it('超过一小时换成小时+分', () => {
    expect(etaLabel([{ id: 'j', progress: 50, createdAtMs: NOW - 90 * MINUTE }], NOW)).toBe(
      '预计还需 1 小时 30 分',
    );
  });

  it('整小时不带"0 分"尾巴', () => {
    expect(etaLabel([{ id: 'j', progress: 50, createdAtMs: NOW - 120 * MINUTE }], NOW)).toBe('预计还需 2 小时');
  });

  it('时钟回拨（server 时间早于 created_at）按 0 处理，不输出负 ETA', () => {
    expect(etaLabel([{ id: 'j', progress: 50, createdAtMs: NOW + 10 * MINUTE }], NOW)).toBe('预计中…');
  });
});

describe('buildStats', () => {
  it('剧数与在跑条数直取，ETA 随行', () => {
    const stats = buildStats(
      input({ dramaCount: 12, running: [{ id: 'j', progress: 50, createdAtMs: NOW - MINUTE }] }),
    );
    expect(stats.dramaCount).toBe(12);
    expect(stats.runningCount).toBe(1);
    expect(stats.runningEtaLabel).toBe('预计还需 1 分');
  });

  it('成品数 = 传入的成片段数', () => {
    expect(buildStats(input({ works: [work('w1', NOW), work('w2', NOW - DAY)] })).workCount).toBe(2);
  });

  it('周增只数近 7 天完成的', () => {
    const works = [work('w1', NOW - DAY), work('w2', NOW - 8 * DAY), work('w3', undefined)];
    const stats = buildStats(input({ works }));
    expect(stats.workCount).toBe(3);
    expect(stats.workWeekDelta).toBe(1);
  });

  it('completed_at 缺失的片不计入周增，但计入总数', () => {
    const stats = buildStats(input({ works: [work('w1', undefined)] }));
    expect(stats.workCount).toBe(1);
    expect(stats.workWeekDelta).toBe(0);
  });

  it('条数触到扫描上限即判溢出：总数标 N+，周增判为不可用', () => {
    const works = Array.from({ length: WORKS_SCAN_LIMIT }, (_, index) => work(`w${String(index)}`, NOW));
    const stats = buildStats(input({ works }));
    expect(stats.workCountOverflow).toBe(true);
    expect(stats.workCount).toBe(WORKS_SCAN_LIMIT);
    expect(stats.workWeekDelta).toBeNull();
  });

  it('差一条到上限不算溢出', () => {
    const works = Array.from({ length: WORKS_SCAN_LIMIT - 1 }, (_, index) => work(`w${String(index)}`, NOW));
    const stats = buildStats(input({ works }));
    expect(stats.workCountOverflow).toBe(false);
    expect(stats.workWeekDelta).toBe(WORKS_SCAN_LIMIT - 1);
  });
});

describe('buildStats：任务状态取不到', () => {
  it('在跑值显示为不可用，且不显示任何 ETA', () => {
    const stats = buildStats(
      input({ jobsAvailable: false, running: [{ id: 'j', progress: 50, createdAtMs: NOW - MINUTE }] }),
    );
    expect(stats.jobsAvailable).toBe(false);
    expect(stats.runningValue).toBe('—');
    expect(stats.runningEtaLabel).toBe('');
  });

  it('取得到时在跑值就是条数', () => {
    const stats = buildStats(input({ running: [{ id: 'j', progress: 50, createdAtMs: NOW - MINUTE }] }));
    expect(stats.jobsAvailable).toBe(true);
    expect(stats.runningValue).toBe('1');
  });

  it('成品数与周增不受任务状态影响（它们来自 export.list_works）', () => {
    const stats = buildStats(input({ jobsAvailable: false, works: [work('w1', NOW)] }));
    expect(stats.workCount).toBe(1);
    expect(stats.workWeekDelta).toBe(1);
  });
});

describe('exportQueueStats：渲染队列 KPI 只认 export 类任务', () => {
  function job(over: Partial<JobInfo> & { type: string }): JobInfo {
    return {
      id: 'j',
      ref_id: 'e1',
      status: 'running',
      progress: 40,
      label: null,
      error: null,
      created_at: NOW - 10 * MINUTE,
      updated_at: NOW,
      ...over,
    };
  }

  it('分析/规划任务不进渲染队列', () => {
    const queue = exportQueueStats(
      [job({ type: 'analysis', ref_id: 'p1' }), job({ type: 'narration', ref_id: 'p1' })],
      true,
      NOW,
    );
    expect(queue.runningCount).toBe(0);
    expect(queue.runningValue).toBe('0');
    expect(queue.etaLabel).toBe('');
  });

  it('在跑 export 计数 + 线性外推 ETA', () => {
    const queue = exportQueueStats([job({ type: 'export', progress: 50 })], true, NOW);
    expect(queue.runningCount).toBe(1);
    expect(queue.etaLabel).toBe('预计还需 10 分');
  });

  it('任务账取不到：条数显示「—」且不给 ETA（0 是谎报）', () => {
    const queue = exportQueueStats([job({ type: 'export', progress: 50 })], false, NOW);
    expect(queue.runningValue).toBe('—');
    expect(queue.etaLabel).toBe('');
  });

  it('失败行只在没有同 ref_id 新一轮在跑时才算待重试', () => {
    const retrying = exportQueueStats(
      [
        job({ id: 'old', type: 'export', ref_id: 'e1', status: 'failed', error: 'x' }),
        job({ id: 'new', type: 'export', ref_id: 'e1', status: 'running', progress: 10 }),
      ],
      true,
      NOW,
    );
    expect(retrying.failedCount).toBe(0);
    const alone = exportQueueStats(
      [job({ type: 'export', ref_id: 'e1', status: 'failed', error: 'x' })],
      true,
      NOW,
    );
    expect(alone.failedCount).toBe(1);
  });
});
