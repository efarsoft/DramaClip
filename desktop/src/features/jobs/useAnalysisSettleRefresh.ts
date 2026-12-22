/** 分析作业终态 → 重拉项目账。
 *
 *  剧壳（顶部 analyzed_count）与保活的规划页（取材 episodes）都只在挂载时拉一次
 *  `project.get`；素材页跑完一批分析后它们不会自己更新。这里订阅全局 jobs 快照，
 *  只在本项目 analysis/prescreen 作业**进入终态**的签名变化时触发调用方 reload。
 *
 *  首次拿到任务账只建立基线，不与挂载首拉重复；进度抖动（running 百分比）不触发。
 */
import { useEffect, useRef } from 'react';
import { useJobsStore } from '../../stores/jobs';
import { analysisSettleSignature } from '../stages/stageState';

interface Baseline {
  readonly projectId: string;
  readonly signature: string;
}

export function useAnalysisSettleRefresh(projectId: string, reload: () => unknown): void {
  const jobs = useJobsStore((state) => state.jobs);
  const available = useJobsStore((state) => state.available);
  const signature = analysisSettleSignature(projectId, jobs);

  const baselineRef = useRef<Baseline | null>(null);
  const reloadRef = useRef(reload);
  reloadRef.current = reload;

  useEffect(() => {
    if (projectId === '' || !available) return;
    const baseline = baselineRef.current;
    // 换剧或首次拿到任务账：只记基线。挂载时的 project.get 已是最新，不补拉。
    if (baseline?.projectId !== projectId) {
      baselineRef.current = { projectId, signature };
      return;
    }
    if (baseline.signature === signature) return;
    baselineRef.current = { projectId, signature };
    void reloadRef.current();
  }, [projectId, available, signature]);
}
