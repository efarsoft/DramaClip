/** 概览页 KPI 与最近方案所需的只读批次数据。
 *
 * 方案/成片账允许缺席：任一 RPC 失败时对应指标为 null，界面显示「—」，
 * 不把“取不到”伪装成 0，也不阻塞项目概览主账。
 */
import { useEffect, useState } from 'react';
import type { ExportJob, NarrationPlan } from '@dramaclip/protocol';
import { exportApi, narrationApi } from '../../services/client';

export interface OverviewMetrics {
  readonly plans: NarrationPlan[] | null;
  readonly exports: ExportJob[] | null;
}

const EMPTY: OverviewMetrics = { plans: null, exports: null };

export function useOverviewMetrics(projectId: string): OverviewMetrics {
  const [metrics, setMetrics] = useState<OverviewMetrics>(EMPTY);

  useEffect(() => {
    let cancelled = false;
    if (projectId === '') {
      setMetrics(EMPTY);
      return;
    }

    async function load(): Promise<void> {
      try {
        const [plansResult, exportsResult] = await Promise.allSettled([
          narrationApi.listPlans(projectId),
          exportApi.list(projectId),
        ]);
        if (cancelled) return;
        setMetrics({
          plans: plansResult.status === 'fulfilled' ? plansResult.value : null,
          exports: exportsResult.status === 'fulfilled' ? exportsResult.value : null,
        });
      } catch {
        if (!cancelled) setMetrics({ plans: null, exports: null });
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  return metrics;
}
