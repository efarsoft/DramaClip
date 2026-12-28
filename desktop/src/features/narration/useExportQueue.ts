/** 阶段④「渲染」提交侧：export.submit 排队所选方案后**展开任务抽屉**看真进度（卷三图4：
 * 不原地假装进度）；守望任务快照，这批全部终态才刷新出片记录，失败原文上屏不截断。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { AutoBatchResult, ExportRejection } from '@dramaclip/protocol';
import { exportApi, type ExportForceOptions } from '../../services/client';
import { isActiveJob, useJobsStore } from '../../stores/jobs';
import { reasonOr } from './poll';

export interface ExportQueue {
  submitting: boolean;
  rejected: ExportRejection[];
  error: string;
  /** 最近一次批量自动导出的分组汇总（跳过/拒绝/失败/计数）；手动提交后清空。 */
  autoReport: AutoBatchResult | null;
  clearAutoReport: () => void;
  /** 至少一个导出任务成功入队时返回 true；全被拒、请求失败或空选返回 false。
   *  options.forceQualityHold 仅用于用户确认过的质量门强制放行（不绕过坏片硬伤）。 */
  run: (planIds: string[], options?: ExportForceOptions) => Promise<boolean>;
  /** 一键选优：服务端在候选里挑第一条可出片方案，命中在途导出时幂等复用。
   *  有导出（含复用在途）即返回 true；全部被拒、失败或无候选返回 false。 */
  runQuick: (projectId: string, planIds: string[]) => Promise<boolean>;
  /** 批量自动导出：按每批上限串行提交，服务端做在途判重/软闸/守卫与致命即停。
   *  有新提交或在途复用返回 true；全部跳过/拒绝/失败或请求异常返回 false，
   *  分组原因保留在 autoReport / error 供就地转人工。 */
  runAutoBatch: (
    projectId: string,
    planIds: string[],
    maxExports: number,
  ) => Promise<boolean>;
}

export function useExportQueue(onDone: () => Promise<void>): ExportQueue {
  const [submitting, setSubmitting] = useState(false);
  const [rejected, setRejected] = useState<ExportRejection[]>([]);
  const [error, setError] = useState('');
  const [autoReport, setAutoReport] = useState<AutoBatchResult | null>(null);
  const [tracked, setTracked] = useState<string[]>([]);
  // 同步消费提交资格：state 闭包要等重渲染才更新，同一次手势的连续点击可能都读到 false。
  // 外部系统仍有在途导出幂等兜底，这里只避免无意义的并发请求。
  const inflightRef = useRef(false);
  const setDrawerOpen = useJobsStore((state) => state.setDrawerOpen);
  const jobs = useJobsStore((state) => state.jobs);

  const run = useCallback(
    async (planIds: string[], options?: ExportForceOptions): Promise<boolean> => {
      if (planIds.length === 0 || inflightRef.current) return false;
      inflightRef.current = true;
      setSubmitting(true);
      setRejected([]);
      setError('');
      setAutoReport(null);
      try {
        const result = options === undefined
          ? await exportApi.submit(planIds)
          : await exportApi.submit(planIds, options);
        setRejected([...result.rejected]);
        const jobIds = result.exports.map((item) => item.job_id);
        if (jobIds.length === 0) return false; // 全被拒：不开抽屉，拒绝原因留在界面
        setTracked(jobIds);
        setDrawerOpen(true);
        return true;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        return false;
      } finally {
        inflightRef.current = false;
        setSubmitting(false);
      }
    },
    [setDrawerOpen],
  );

  const runQuick = useCallback(
    async (projectId: string, planIds: string[]): Promise<boolean> => {
      if (!projectId || planIds.length === 0 || inflightRef.current) return false;
      inflightRef.current = true;
      setSubmitting(true);
      setRejected([]);
      setError('');
      setAutoReport(null);
      try {
        const result = await exportApi.quickCut(projectId, planIds);
        setRejected([...result.rejected]);
        if (result.exports.length === 0) return false; // 无一条可入队：拒绝原因留在界面
        // 复用在途导出时没有新 job_id：抽屉照开（看那条在途作业），但不启动终态守望。
        const jobIds = result.exports
          .map((item) => item.job_id)
          .filter((jobId): jobId is string => Boolean(jobId));
        if (jobIds.length > 0) setTracked(jobIds);
        setDrawerOpen(true);
        return true;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        return false;
      } finally {
        inflightRef.current = false;
        setSubmitting(false);
      }
    },
    [setDrawerOpen],
  );

  const clearAutoReport = useCallback(() => {
    setAutoReport(null);
  }, []);

  const runAutoBatch = useCallback(
    async (projectId: string, planIds: string[], maxExports: number): Promise<boolean> => {
      if (!projectId || planIds.length === 0 || inflightRef.current) return false;
      inflightRef.current = true;
      setSubmitting(true);
      setRejected([]);
      setError('');
      setAutoReport(null);
      try {
        const result = await exportApi.autoBatch(projectId, { planIds, maxExports });
        setAutoReport(result);
        // 复用在途导出可能没有新 job_id：有新作业才启动终态守望；抽屉照开看在途那条。
        const jobIds = result.exports
          .map((item) => item.job_id)
          .filter((jobId): jobId is string => Boolean(jobId));
        if (jobIds.length > 0) setTracked(jobIds);
        if (result.exports.length > 0) setDrawerOpen(true);
        // submitted + deduped 才算被批次接受；其余停在汇总面板，不跳走。
        return result.summary.submitted + result.summary.deduped > 0;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        return false;
      } finally {
        inflightRef.current = false;
        setSubmitting(false);
      }
    },
    [setDrawerOpen],
  );

  // 守望：这批作业都进了快照且都不再活跃 → 刷记录；失败把原文说出来（不当成功报）。
  // 快照还没见到这批作业时不动——取不到 ≠ 已完成。
  useEffect(() => {
    if (tracked.length === 0) return;
    const found = jobs.filter((job) => tracked.includes(job.id));
    if (found.length === 0 || found.some((job) => isActiveJob(job))) return;
    const failed = found.filter((job) => job.status === 'failed');
    if (failed.length > 0) {
      const detail = failed.map((job) => reasonOr(job.error ?? undefined, `作业 ${job.id}`)).join('；');
      setError(`${String(failed.length)} 条出片失败：${detail}`);
    }
    setTracked([]);
    void onDone();
  }, [jobs, tracked, onDone]);

  return {
    submitting,
    rejected,
    error,
    autoReport,
    clearAutoReport,
    run,
    runQuick,
    runAutoBatch,
  };
}
