/** 规划页取材范围状态：派生实际集 ID、校验提示，并从最近批次恢复。 */
import { useEffect, useMemo, useState } from 'react';
import type { Episode } from '@dramaclip/protocol';
import {
  ALL_EPISODE_SCOPE,
  episodeIdsForScope,
  scopeFromEpisodeIds,
  scopeProblem,
  type EpisodeScope,
} from './episodeScope';
import type { PlanBatchSpec } from './usePlanBatch';

export function useGenerationScope(
  episodes: readonly Episode[],
  spec: PlanBatchSpec | null,
): {
  scope: EpisodeScope;
  selectedIds: string[];
  scopeError: string;
  requestEpisodeIds: string[] | null;
  setScope: (scope: EpisodeScope) => void;
} {
  const [scope, setScope] = useState<EpisodeScope>(ALL_EPISODE_SCOPE);
  const selectedIds = useMemo(() => episodeIdsForScope(episodes, scope), [episodes, scope]);
  const scopeError = episodes.length > 0 ? scopeProblem(episodes, scope) : '';

  useEffect(() => {
    if (spec === null) return;
    setScope(
      spec.episodeIds && spec.episodeIds.length > 0
        ? scopeFromEpisodeIds(spec.episodeIds)
        : ALL_EPISODE_SCOPE,
    );
  }, [spec]);

  return {
    scope,
    selectedIds,
    scopeError,
    requestEpisodeIds: scope.type === 'all' ? null : selectedIds,
    setScope,
  };
}
