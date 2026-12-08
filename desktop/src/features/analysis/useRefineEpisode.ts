/** 精修本集（Fun-ASR-Nano）：资产按需下载 → 跑作业 → 轮询到结束。
 *
 * 下载只在业主主动点「精修本集」且资产缺失时发生——910MB 权重 + 10MB 运行时
 * 不预装，没点过的人一个字节都不占。
 */
import { App } from 'antd';
import { useCallback, useState } from 'react';
import { analysisApi, modelsApi, nanoRuntimeApi } from '../../services/client';

/** 服务端「资产未就绪」码：不是错误，是还没下载。 */
const NOT_READY_MARK = '[-32208]';

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

/** 轮询一个作业到终态；返回是否成功。 */
async function waitJob(jobId: string): Promise<boolean> {
  for (;;) {
    const status = await analysisApi.status(jobId);
    if (status.status === 'completed') return true;
    if (status.status === 'failed' || status.status === 'cancelled') return false;
    await sleep(1500);
  }
}

function isNotReady(error: unknown): boolean {
  return error instanceof Error && error.message.includes(NOT_READY_MARK);
}

export function useRefineEpisode(
  projectId: string,
  episodeId: string,
  onDone: () => void,
): { running: boolean; run: () => Promise<void> } {
  const { modal, message } = App.useApp();
  const [running, setRunning] = useState(false);

  /** 缺资产时弹确认并把两段资产装齐；返回是否可以继续精修。 */
  const ensureAssets = useCallback(async (): Promise<boolean> => {
    const status = await nanoRuntimeApi.status();
    if (status.ready) return true;
    const agreed = await new Promise<boolean>((resolve) => {
      modal.confirm({
        title: '精修需要先下载模型',
        content:
          `Fun-ASR-Nano 精修通道还没装好（${status.ready_reason}）。` +
          `共约 ${status.size_label || '920MB'}，装一次之后所有集都能用。现在下载吗？`,
        okText: '下载并精修',
        cancelText: '以后再说',
        onOk: () => {
          resolve(true);
        },
        onCancel: () => {
          resolve(false);
        },
      });
    });
    if (!agreed) return false;
    if (!status.model_ready) {
      const job = await modelsApi.download(nanoRuntimeApi.modelId);
      if (!(await waitJob(job.job_id))) {
        message.error('精修模型下载没完成，模型页可以看到原因');
        return false;
      }
    }
    if (!status.runtime_ready) {
      const job = await nanoRuntimeApi.install();
      if (!(await waitJob(job.job_id))) {
        message.error('精修运行时安装没完成，模型页可以看到原因');
        return false;
      }
    }
    return true;
  }, [message, modal]);

  const run = useCallback(async (): Promise<void> => {
    if (episodeId === '') return;
    setRunning(true);
    try {
      const { job_id } = await analysisApi.refineEpisode(projectId, episodeId);
      if (await waitJob(job_id)) onDone();
      else message.error('精修没跑完，任务列表里可以看到原因');
    } catch (error) {
      if (!isNotReady(error)) throw error;
      if (!(await ensureAssets())) return;
      const { job_id } = await analysisApi.refineEpisode(projectId, episodeId);
      if (await waitJob(job_id)) onDone();
      else message.error('精修没跑完，任务列表里可以看到原因');
    } finally {
      setRunning(false);
    }
  }, [ensureAssets, episodeId, message, onDone, projectId]);

  return { running, run };
}
