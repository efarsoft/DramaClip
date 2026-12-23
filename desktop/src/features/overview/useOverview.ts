/** 概览块的数据：一条只读聚合 + 一条梗概生成，互不牵连。
 *
 * 首屏只发 `project.overview`（不碰 LLM）；拿到 `narrative.state === 'empty'` 时才在
 * 后台补一次生成——生成中显示骨架而不是空白，失败只坏梗概那一块（方案 §13.5）。
 * 一轮挂载只自动补一次：失败 24 小时不重试的纪律由服务端把关，前端别偷偷连点。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { OverviewNarrative, OverviewStorylines, ProjectOverview } from '@dramaclip/protocol';
import { projectApi } from '../../services/client';
import {
  SPEAKER_MAPPING_CHANGED_EVENT,
  type SpeakerMappingChangedDetail,
} from '../../services/speakerMappingEvents';

export interface OverviewState {
  readonly data: ProjectOverview | null;
  readonly error: string | null;
  readonly generating: boolean;
  /** 故事线候选生成中（概览「重新生成/生成故事线」按钮 loading）。 */
  readonly generatingStorylines: boolean;
  readonly reload: () => Promise<void>;
  /** 生成结果是否为可展示的 ready；失败已落到 narrative 行内态，调用方只决定提示。 */
  readonly generate: (force?: boolean) => Promise<boolean>;
  readonly generateStorylines: (force?: boolean) => Promise<boolean>;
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
  const [generatingStorylines, setGeneratingStorylines] = useState(false);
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

  const generateStorylines = useCallback(
    async (force = false): Promise<boolean> => {
      setGeneratingStorylines(true);
      try {
        const storylines: OverviewStorylines = await projectApi.overviewStorylines(projectId, force);
        setData((previous) => (previous === null ? previous : { ...previous, storylines }));
        return storylines.state === 'ready';
      } catch (failure) {
        const reason = reasonOf(failure);
        setError(reason);
        return false;
      } finally {
        setGeneratingStorylines(false);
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

  // 概览面板被 DramaShell 保活：在分析页改名/采纳建议后靠事件主动重载，
  // 否则关键人物仍显示旧的「S0x 未命名」，直到切项目或重进。
  useEffect(() => {
    const onMappingChanged = (event: Event): void => {
      const detail = (event as CustomEvent<SpeakerMappingChangedDetail>).detail;
      if (detail.projectId === projectId) {
        void reload();
      }
    };
    window.addEventListener(SPEAKER_MAPPING_CHANGED_EVENT, onMappingChanged);
    return () => {
      window.removeEventListener(SPEAKER_MAPPING_CHANGED_EVENT, onMappingChanged);
    };
  }, [projectId, reload]);

  return {
    data, error, generating, generatingStorylines, reload, generate, generateStorylines,
  };
}
