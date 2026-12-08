/** 剧集档案的界面侧逻辑：状态文案 + 读取/重算。
 *
 * 单独成文件是为了让 `StoryBibleRow` 只导出组件（react-refresh 只对纯组件文件生效），
 * 也让人物卡不因为多了一个"块"而长出上百行。
 *
 * 文案口径：过期说「分析更新过」而不是「出错了」——它不是坏，是跟不上片子了。
 */
import { useCallback, useEffect, useState } from 'react';
import type { StoryBibleResult } from '@dramaclip/protocol';
import { analysisApi } from '../../services/client';

/** 三态一行话：没建 / 过期 / 可用。每种都带下一步，不用「异常」这种没有动作的词。 */
export function storyBibleNote(state: StoryBibleResult | null): string {
  if (state === null) return '档案：读不到（不影响出片）';
  if (!state.present || !state.payload) return '档案：还没建（按当前转写生成一份）';
  const named = state.payload.characters.filter((person) => person.named).length;
  const total = state.payload.characters.length;
  const head = `${String(state.payload.analyzed_episodes)} 集 · ${String(named)}/${String(total)} 人有名字`;
  return state.stale ? `档案：${head}，分析更新过，建议重算` : `档案：${head}`;
}

/** 读档案 + 重算。读失败静默（旧服务端/还没建都不该挡住人物表）。 */
export function useStoryBible(projectId: string): {
  state: StoryBibleResult | null;
  running: boolean;
  rebuild: () => Promise<StoryBibleResult | null>;
} {
  const [state, setState] = useState<StoryBibleResult | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    let alive = true;
    analysisApi
      .storyBible(projectId)
      .then((res) => {
        if (alive) setState(res);
      })
      .catch(() => {
        /* 读不到=还没建过或服务端旧版本，静默 */
      });
    return () => {
      alive = false;
    };
  }, [projectId]);

  const rebuild = useCallback(async (): Promise<StoryBibleResult | null> => {
    setRunning(true);
    try {
      const res = await analysisApi.rebuildStoryBible(projectId);
      setState(res);
      return res;
    } finally {
      setRunning(false);
    }
  }, [projectId]);

  return { state, running, rebuild };
}
