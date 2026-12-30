/** 故事理解（只读）界面侧逻辑：状态文案 + 读取/重算/导出。
 *
 * 文案口径与剧集档案一致：过期说「分析更新过」而不是「出错了」。
 * 这一层只读已有分析产物，不覆盖故事档案与人物映射，也没有改写/新剧生成入口。
 */
import { useCallback, useEffect, useState } from 'react';
import type {
  StoryUnderstandingExportResult,
  StoryUnderstandingResult,
} from '@dramaclip/protocol';
import { analysisApi } from '../../services/client';

/** 三态一行话：没建 / 过期 / 可用。读不到时也说清不影响出片。 */
export function storyUnderstandingNote(state: StoryUnderstandingResult | null): string {
  if (state === null) return '故事理解：读不到（不影响出片）';
  if (!state.present || !state.payload) return '故事理解：还没生成（按当前分析生成一份）';
  const payload = state.payload;
  const head = `${String(payload.analyzed_episodes)} 集 · ${String(payload.motifs.length)} 个母题候选`;
  return state.stale === true
    ? `故事理解：${head}，分析更新过，建议重算`
    : `故事理解：${head}`;
}

/** 读故事理解 + 重算 + 导出。读失败静默（旧服务端/还没生成都不该挡住抽屉）。 */
export function useStoryUnderstanding(projectId: string): {
  state: StoryUnderstandingResult | null;
  running: boolean;
  rebuild: () => Promise<StoryUnderstandingResult | null>;
  exportReport: () => Promise<StoryUnderstandingExportResult | null>;
} {
  const [state, setState] = useState<StoryUnderstandingResult | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    let alive = true;
    analysisApi
      .storyUnderstanding(projectId)
      .then((res) => {
        if (alive) setState(res);
      })
      .catch(() => {
        /* 读不到=还没生成过或服务端旧版本，静默 */
      });
    return () => {
      alive = false;
    };
  }, [projectId]);

  const rebuild = useCallback(async (): Promise<StoryUnderstandingResult | null> => {
    setRunning(true);
    try {
      const res = await analysisApi.rebuildStoryUnderstanding(projectId);
      setState(res);
      return res;
    } finally {
      setRunning(false);
    }
  }, [projectId]);

  const exportReport = useCallback(async (): Promise<StoryUnderstandingExportResult | null> => {
    setRunning(true);
    try {
      return await analysisApi.exportStoryUnderstanding(projectId);
    } finally {
      setRunning(false);
    }
  }, [projectId]);

  return { state, running, rebuild, exportReport };
}
