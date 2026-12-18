/** 工具箱异步作业轮询：每 2s 查一次直至终态；连续 3 次查询失败判异常终止。
 * 组件卸载即停；RPC 慢于间隔时不堆叠查询（防重入）。 */
import { useCallback, useEffect, useRef } from 'react';
import type { ToolsGetResultResult } from '@dramaclip/protocol';
import { toolsApi } from '../../services/client';

type DoneHandler = (detail: ToolsGetResultResult) => void;

export function useToolJobPoll(): {
  start: (jobId: string, onDone: DoneHandler) => void;
} {
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const failures = useRef(0);

  const stop = useCallback((): void => {
    if (timer.current !== null) {
      clearInterval(timer.current);
      timer.current = null;
    }
  }, []);

  useEffect(() => stop, [stop]);

  const start = useCallback(
    (jobId: string, onDone: DoneHandler): void => {
      stop();
      failures.current = 0;
      let inFlight = false;
      timer.current = setInterval(() => {
        if (inFlight) return;
        inFlight = true;
        void toolsApi
          .getResult(jobId)
          .then((detail) => {
            inFlight = false;
            if (detail.status === 'running' || detail.status === 'pending') return;
            stop();
            onDone(detail);
          })
          .catch(() => {
            inFlight = false;
            failures.current += 1;
            if (failures.current >= 3) {
              stop();
              onDone({
                status: 'failed',
                error: '查询作业状态失败（服务无响应），请重试',
              });
            }
          });
      }, 2000);
    },
    [stop],
  );

  return { start };
}
