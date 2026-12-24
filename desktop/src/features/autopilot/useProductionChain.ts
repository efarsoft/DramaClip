/** 项目级自动链轮询与暂停/继续/终止动作。
 *
 * 轮询节奏跟状态走：正在分析/规划/出片/渲染时较快刷新；待人工、暂停、致命终态
 * 与没有链时降频，只用于同步外部改动。切项目或卸载后旧响应不得回写；动作始终
 * 携带当前 version 做 CAS，冲突或失败后强制拉一次最新链，避免拿旧版本反复重试。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { productionChainApi } from '../../services/productionChainApi';
import {
  selectAutopilotChain,
  type ChainControlAction,
  type ProductionChain,
} from './chainModel';
import type { PlanScope } from './planScopePrefs';

const ACTIVE_POLL_MS = 4000;
const IDLE_POLL_MS = 15000;

export type { ChainControlAction };

export interface ProductionChainController {
  /** 当前应在自动驾驶条展示的链；无活跃/致命召回链时为 null。 */
  chain: ProductionChain | null;
  /** 首次列表尚未返回；后台轮询刷新不重新置 true。 */
  loading: boolean;
  actionPending: ChainControlAction | null;
  /** 最近一次控制动作的可展示错误；成功或用户关闭后清空。 */
  actionError: string;
  /** 首次手动开启自动链的提交态。 */
  starting: boolean;
  /** 开启失败（含已有活跃链冲突）的可展示错误；关闭后清空。 */
  startError: string;
  refresh: () => Promise<void>;
  act: (action: ChainControlAction) => Promise<boolean>;
  start: (batchCap: number, plan: PlanScope) => Promise<boolean>;
  clearActionError: () => void;
  clearStartError: () => void;
}

function errorMessage(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function pollDelay(chain: ProductionChain | null): number {
  if (chain !== null && (chain.status === 'running' || chain.status === 'enrolled')) {
    return ACTIVE_POLL_MS;
  }
  return IDLE_POLL_MS;
}

const ACTION_ERROR_PREFIX: Record<ChainControlAction, string> = {
  pause: '暂停失败',
  resume: '继续失败',
  cancel: '终止失败',
};

export function useProductionChain(projectId: string): ProductionChainController {
  const [chain, setChain] = useState<ProductionChain | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionPending, setActionPending] = useState<ChainControlAction | null>(null);
  const [actionError, setActionError] = useState('');
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState('');

  // 请求资格：切项目/卸载使序号失效；chainRef 让定时器与动作读到最新 version。
  // 轮询由 setTimeout 自调度（上一次结束才排下一次），不需要跨项目的在途锁——
  // 否则旧项目请求未返回时，新项目首轮会被误跳过；只读并发由序号归属兜底。
  const requestSeq = useRef(0);
  const actionInflight = useRef(false);
  const startInflight = useRef(false);
  const chainRef = useRef<ProductionChain | null>(null);
  chainRef.current = chain;

  const refresh = useCallback(async (): Promise<void> => {
    if (!projectId) return;
    const seq = requestSeq.current;
    try {
      const rows = await productionChainApi.list(projectId);
      if (seq === requestSeq.current) {
        setChain(selectAutopilotChain(rows));
      }
    } catch {
      // 后台轮询失败保留上一条与界面，不把瞬时 RPC 抖动弹成阻断错误；
      // 首次失败时结束 loading，条按「无链」不渲染，下个周期继续尝试。
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    requestSeq.current += 1;
    setChain(null);
    setLoading(true);
    setActionError('');
    setStartError('');

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const scheduleNext = (): void => {
      if (cancelled) return;
      timer = setTimeout(() => {
        void tick();
      }, pollDelay(chainRef.current));
    };

    const tick = async (): Promise<void> => {
      await refresh();
      scheduleNext();
    };

    void tick();

    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [refresh]);

  const act = useCallback(async (action: ChainControlAction): Promise<boolean> => {
    const current = chainRef.current;
    if (current === null || actionInflight.current) return false;
    actionInflight.current = true;
    setActionPending(action);
    setActionError('');
    try {
      const updated = await productionChainApi[action](current.id, current.version);
      setChain(updated);
      return true;
    } catch (cause) {
      setActionError(`${ACTION_ERROR_PREFIX[action]}：${errorMessage(cause)}`);
      // CAS 版本冲突或状态已被后台推进：立即拉最新链，让按钮/version 与服务端对齐。
      await refresh();
      return false;
    } finally {
      actionInflight.current = false;
      setActionPending(null);
    }
  }, [refresh]);

  const clearActionError = useCallback(() => {
    setActionError('');
  }, []);

  const start = useCallback(
    async (batchCap: number, plan: PlanScope): Promise<boolean> => {
      if (!projectId || startInflight.current) return false;
      startInflight.current = true;
      setStarting(true);
      setStartError('');
      try {
        const created = await productionChainApi.start(projectId, {
          trigger: 'manual',
          settings: {
            batch_exports: batchCap,
            plan: { modes: plan.modes, k: plan.k },
          },
        });
        setChain(created);
        return true;
      } catch (cause) {
        setStartError(`开启自动出片失败：${errorMessage(cause)}`);
        // 常见冲突是已有活跃链（含暂停/待人工）：强制拉取让状态条接管，而不是重复建链。
        await refresh();
        return false;
      } finally {
        startInflight.current = false;
        setStarting(false);
      }
    },
    [projectId, refresh],
  );

  const clearStartError = useCallback(() => {
    setStartError('');
  }, []);

  return {
    chain,
    loading,
    actionPending,
    actionError,
    starting,
    startError,
    refresh,
    act,
    start,
    clearActionError,
    clearStartError,
  };
}
