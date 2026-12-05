/** 自动识别人物（2.2）：申一次 `analysis.rebuild_speakers`，轮询到结束再刷新。
 *
 * 与服务端同一口径：只补算没算过的集，已有质心的集直接复用——所以按钮可以随时按，
 * 代价≈「还没识别过的集数 × 每集抽音 2~5s」。
 */
import { useCallback, useState } from 'react';
import { analysisApi } from '../../services/client';

export function useRebuildSpeakers(
  projectId: string,
  onDone: () => void,
): { running: boolean; message: string; run: () => Promise<void> } {
  const [running, setRunning] = useState(false);
  const [message, setMessage] = useState('');

  const run = useCallback(async (): Promise<void> => {
    setRunning(true);
    setMessage('正在识别人物…');
    try {
      const { job_id } = await analysisApi.rebuildSpeakers(projectId);
      for (;;) {
        const status = await analysisApi.status(job_id);
        if (status.message) setMessage(status.message);
        if (status.status === 'completed') {
          setMessage('人物识别完成');
          onDone();
          return;
        }
        if (status.status === 'failed') {
          setMessage(`人物识别失败：${status.error ?? '未知错误'}`);
          return;
        }
        if (status.status === 'cancelled') {
          setMessage('人物识别已取消');
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    } catch (error) {
      setMessage(`人物识别没跑起来：${String(error)}`);
    } finally {
      setRunning(false);
    }
  }, [onDone, projectId]);

  return { running, message, run };
}
