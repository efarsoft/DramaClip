/** 规划页 AI 模式推荐：首次自动选择，用户显式重算时才覆盖当前勾选。 */
import { useCallback, useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import type { ModeRecommendation, NarrationMode } from '@dramaclip/protocol';
import { narrationApi } from '../../services/client';

export function useModeRecommendation(
  projectId: string,
  serviceState: string,
  setModes: Dispatch<SetStateAction<NarrationMode[]>>,
): {
  recommendation: ModeRecommendation | null;
  recLoading: boolean;
  reroll: () => void;
} {
  const [recommendation, setRecommendation] = useState<ModeRecommendation | null>(null);
  const [recLoading, setRecLoading] = useState(false);

  useEffect(() => {
    if (serviceState !== 'ready' || projectId === '') return;
    let cancelled = false;
    setRecLoading(true);
    narrationApi
      .recommendModes(projectId)
      .then((rec) => {
        if (!cancelled) setRecommendation(rec);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setRecLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, serviceState]);

  useEffect(() => {
    if (recommendation === null) return;
    setModes((prev) => {
      if (prev.length > 0) return prev;
      return recommendation.modes.map((item) => item.mode);
    });
  }, [recommendation, setModes]);

  const reroll = useCallback(() => {
    setRecLoading(true);
    narrationApi
      .recommendModes(projectId, true)
      .then((rec) => {
        setRecommendation(rec);
        setModes(rec.modes.map((item) => item.mode));
      })
      .catch(() => undefined)
      .finally(() => {
        setRecLoading(false);
      });
  }, [projectId, setModes]);

  return { recommendation, recLoading, reroll };
}
