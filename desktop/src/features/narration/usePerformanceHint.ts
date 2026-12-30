/** 本剧历史回流建议（只读）：有足够回流样本才显示；读不到不打扰。 */
import { useEffect, useState } from 'react';
import type { PerformanceHint } from '@dramaclip/protocol';
import { exportApi } from '../../services/client';

export function usePerformanceHint(projectId: string, serviceState: string): PerformanceHint | null {
  const [hint, setHint] = useState<PerformanceHint | null>(null);

  useEffect(() => {
    if (serviceState !== 'ready' || projectId === '') return;
    let cancelled = false;
    void Promise.resolve()
      .then(() => exportApi.performanceHint(projectId))
      .then((res) => {
        if (!cancelled) setHint(res);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [projectId, serviceState]);

  return hint;
}
