/** 概览块的数据：一条只读聚合 + 一条梗概生成，互不牵连。
 *
 * 首屏只发 `project.overview`（不碰 LLM）；拿到 `narrative.state === 'empty'` 时才在
 * 后台补一次生成——生成中显示骨架而不是空白，失败只坏梗概那一块（方案 §13.5）。
 * 一轮挂载只自动补一次：失败 24 小时不重试的纪律由服务端把关，前端别偷偷连点。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { OverviewNarrative, ProjectOverview } from '@dramaclip/protocol';
import { projectApi } from '../../services/client';

export interface OverviewState {
  readonly data: ProjectOverview | null;
  readonly error: string | null;
  readonly generating: boolean;
  readonly reload: () => Promise<void>;
  /** 生成结果是否为可展示的 ready；失败已落到 narrative 行内态，调用方只决定提示。 */
  readonly generate: (force?: boolean) => Promise<boolean>;
}

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message !== '' ? error.message : String(error);
}

/** RPC 直接失败（如还没有可引用的分析档案）时，把错误落成梗概块的 failed 视图，
 *  让行内「重试」与失败文案接管，而不是停在 empty 又被外层误报「写好了」。 */
function failedNarrative(failure: string): OverviewNarrative {
  return {
    state: 'failed',
    logline: null,
    throughline: null,
    basis_episodes: [],
    stale: null,
    failure,
    at: null,
  };
}

export function useOverview(projectId: string): OverviewState {
  const [data, setData] = useState<ProjectOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const autoTried = useRef(false);

  const generate = useCallback(
    async (force = false): Promise<boolean> => {
      setGenerating(true);
      try {
        const narrative: OverviewNarrative = await projectApi.overviewNarrative(projectId, force);
        setData((previous) => (previous === null ? previous : { ...previous, narrative }));
        // unavailable/failed 是服务端正常返回的非成功态：不能弹「写好了」。
        return narrative.state === 'ready';
      } catch (failure) {
        const reason = reasonOf(failure);
        setError(reason);
        setData((previous) =>
          previous === null ? previous : { ...previous, narrative: failedNarrative(reason) },
        );
        return false;
      } finally {
        setGenerating(false);
      }
    },
    [projectId],
  );

  const reload = useCallback(async (): Promise<void> => {
    try {
      const next = await projectApi.overview(projectId);
      setData(next);
      setError(null);
      // 首屏不阻塞：梗概为空才补一次，生成中由 generating 驱动骨架。
      if (!autoTried.current && next.narrative.state === 'empty' && next.analyzed_numbers.length > 0) {
        autoTried.current = true;
        void generate(false);
      }
      return;
    } catch (failure) {
      setError(reasonOf(failure));
    }
  }, [generate, projectId]);

  useEffect(() => {
    autoTried.current = false;
    void reload();
  }, [reload]);

  return { data, error, generating, reload, generate };
}
