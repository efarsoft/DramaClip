/** 任务喂数：全局唯一轮询点，快照写 stores/jobs；顺带挂载任务抽屉。
 *  状态变化靠 jobs.changed，高频进度靠 progress.update；轮询只做兜底。
 *  页面隐藏（最小化/切走）时 tick 直接空转不发包，回前台 visibilitychange 立即补一发——
 *  看不见的页面不该持续打扰服务；完成通知等回前台一并到，不丢账。 */
import { useEffect, useRef, type ReactElement } from 'react';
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
  const refreshToken = useJobsStore((state) => state.refreshToken);
  // guard 必须跨 effect 存活：drawer/fast/refresh 变化会重建 effect，旧 RPC 仍在途时
  // 新 effect 不能立刻再发一发。pending 保证旧请求结束后由最新 tick 补上刷新。
  const inFlight = useRef(false);
  const pending = useRef(false);
  const tickRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    if (serviceState !== 'ready') return;
    let stopped = false;
    const tick = (): void => {
      if (document.hidden) return;
      if (inFlight.current) {
        pending.current = true;
        return;
      }
      inFlight.current = true;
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
          inFlight.current = false;
          if (pending.current) {
            pending.current = false;
            tickRef.current();
          }
        });
    };
    tickRef.current = tick;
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
      if (tickRef.current === tick) tickRef.current = () => undefined;
    };
  }, [serviceState, drawerOpen, fast, refreshToken]);

  return (
    <>
      <JobDrawer />
      <ExportToast />
    </>
  );
}
