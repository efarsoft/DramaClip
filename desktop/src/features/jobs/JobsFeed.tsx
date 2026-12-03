/** 任务喂数：全局唯一轮询点，快照写 stores/jobs；顺带挂载任务抽屉。
 *  状态变化靠 jobs.changed，高频进度靠 progress.update；轮询只做兜底。
 *  页面隐藏（最小化/切走）时 tick 直接空转不发包，回前台 visibilitychange 立即补一发——
 *  看不见的页面不该持续打扰服务；完成通知等回前台一并到，不丢账。 */
import { useEffect, type ReactElement } from 'react';
import { jobsApi } from '../../services/client';
import { useJobsStore } from '../../stores/jobs';
import { useUiStore } from '../../stores/ui';
import { JobDrawer } from './JobDrawer';
import { ExportToast } from './ExportToast';

/** 事件（jobs.changed / progress.update）已即时进 store；轮询降级为丢事件/重连兜底。
 *  抽屉开着 15s、有快消费 5s、关着 30s——原来的 2s/10s 主要是在替通知面打工。 */
const OPEN_INTERVAL_MS = 15_000;
const FAST_INTERVAL_MS = 5_000;
const CLOSED_INTERVAL_MS = 30_000;
/** 服务端对 limit 的上限就是 200；超出部分抽屉里如实写「仅显示最近 200 条」。 */
const LIST_LIMIT = 200;

export function JobsFeed(): ReactElement {
  const serviceState = useUiStore((state) => state.serviceState);
  const drawerOpen = useJobsStore((state) => state.drawerOpen);
  const fast = useJobsStore((state) => state.fast);

  useEffect(() => {
    if (serviceState !== 'ready') return;
    let stopped = false;
    // in-flight 防重入（P2-8）：RPC 慢于间隔时定时器会堆叠请求——上一发没回来
    // 就不发下一发，服务端只见到串行查询。
    let inFlight = false;
    const tick = (): void => {
      if (document.hidden || inFlight) return;
      inFlight = true;
      jobsApi
        .list(LIST_LIMIT)
        .then((result) => {
          if (!stopped) useJobsStore.getState().setSnapshot(result.jobs, result.server_time_ms);
        })
        .catch((error: unknown) => {
          if (stopped) return;
          const reason = error instanceof Error && error.message !== '' ? error.message : String(error);
          useJobsStore.getState().setUnavailable(reason);
        })
        .finally(() => {
          inFlight = false;
        });
    };
    tick();
    const interval = drawerOpen
      ? OPEN_INTERVAL_MS
      : fast > 0
        ? FAST_INTERVAL_MS
        : CLOSED_INTERVAL_MS;
    const timer = setInterval(tick, interval);
    const onVisibility = (): void => {
      if (!document.hidden) tick();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [serviceState, drawerOpen, fast]);

  return (
    <>
      <JobDrawer />
      <ExportToast />
    </>
  );
}
