/** 一键引导的串装链：audio.cpp 语音运行时 → MOSS 识别模型。
 *
 * 自愈重入：动手前先查现状——运行时已装即跳过、模型已 installed 即跳过，
 * 失败后重试天然从断点续走。进度分两源：运行时阶段读 job，模型下载阶段读
 * 全局 ui store 的 modelDownloads。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { audiocppRuntimeApi, jobsApi, modelsApi } from '../../services/client';
import { requestCancel } from '../engines/downloadCancel';
import { errorText } from '../engines/errorText';
import { RECOMMENDED_CHAIN } from './onboardingModel';

export type ChainPhase =
  | { readonly kind: 'idle' }
  | { readonly kind: 'runtime'; readonly progress: number; readonly stage: string }
  | { readonly kind: 'download'; readonly modelId: string; readonly modelName: string; readonly index: number; readonly total: number }
  | { readonly kind: 'done' }
  | { readonly kind: 'error'; readonly problem: string };

const POLL_MS = 3_000;
const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

export interface OnboardingChain {
  readonly phase: ChainPhase;
  readonly startRecommended: () => void;
  readonly cancel: () => void;
}

export function useOnboardingChain(onChanged: () => void): OnboardingChain {
  const [phase, setPhase] = useState<ChainPhase>({ kind: 'idle' });
  const cancelRequested = useRef(false);
  const runtimeJobId = useRef('');
  const activeModelId = useRef('');
  const unmounted = useRef(false);

  useEffect(() => {
    unmounted.current = false;
    return () => {
      unmounted.current = true;
    };
  }, []);

  const settle = useCallback((next: ChainPhase): void => {
    if (!unmounted.current) setPhase(next);
  }, []);

  const isCancelled = useCallback((): boolean => cancelRequested.current || unmounted.current, []);

  const cancel = useCallback((): void => {
    cancelRequested.current = true;
    if (runtimeJobId.current !== '') void jobsApi.cancel(runtimeJobId.current).catch(() => undefined);
    if (activeModelId.current !== '') {
      void requestCancel(activeModelId.current).catch(() => undefined);
    }
  }, []);

  const waitForModel = useCallback(
    async (model: { model_id: string; name: string }): Promise<boolean> => {
      for (;;) {
        if (cancelRequested.current || unmounted.current) return false;
        await sleep(POLL_MS);
        const { jobs } = await jobsApi.list(200, true);
        const stillRunning = jobs.some((j) => j.type === 'model_download' && j.ref_id === model.model_id);
        if (stillRunning) continue;
        const list = await modelsApi.list();
        const row = list.find((m) => m.model_id === model.model_id);
        if (row?.status === 'installed') return true;
        throw new Error(`${model.name}：下载未完成（服务端已无在跑任务但模型未就位）`);
      }
    },
    [],
  );

  const runChain = useCallback(async (): Promise<void> => {
    cancelRequested.current = false;
    try {
      const status = await audiocppRuntimeApi.status();
      if (!status.installed) {
        settle({ kind: 'runtime', progress: 0, stage: '准备安装 audio.cpp 语音运行时' });
        const { job_id } = await audiocppRuntimeApi.install();
        runtimeJobId.current = job_id;
        for (;;) {
          if (isCancelled()) {
            runtimeJobId.current = '';
            settle({ kind: 'idle' });
            return;
          }
          await sleep(POLL_MS);
          const { job } = await jobsApi.get(job_id);
          if (job.status === 'completed') break;
          if (job.status === 'failed') {
            throw new Error(`audio.cpp 语音运行时安装失败：${job.error ?? '服务端未给出原因'}`);
          }
          settle({ kind: 'runtime', progress: job.progress, stage: job.label ?? '' });
        }
        runtimeJobId.current = '';
      }
      const queue: readonly { modelId: string; modelName: string }[] = RECOMMENDED_CHAIN.map(
        (modelId) => ({ modelId, modelName: '' }),
      );
      for (let index = 0; index < queue.length; index += 1) {
        const item = queue[index];
        if (item === undefined) continue;
        if (isCancelled()) return;
        activeModelId.current = item.modelId;
        const list = await modelsApi.list();
        const row = list.find((m) => m.model_id === item.modelId);
        if (row?.status === 'installed') continue;
        const name = row?.name ?? item.modelId;
        settle({ kind: 'download', modelId: item.modelId, modelName: name, index: index + 1, total: queue.length });
        try {
          await modelsApi.download(item.modelId);
        } catch (error: unknown) {
          const text = errorText(error, '下载任务创建失败');
          if (!text.includes('已安装')) throw new Error(text, { cause: error });
        }
        const ok = await waitForModel({ model_id: item.modelId, name });
        if (!ok) {
          activeModelId.current = '';
          settle({ kind: 'idle' });
          return;
        }
        activeModelId.current = '';
      }
      activeModelId.current = '';
      settle({ kind: 'done' });
      onChanged();
    } catch (error: unknown) {
      if (isCancelled()) return;
      settle({ kind: 'error', problem: errorText(error, '本地识别准备失败：服务端未给出原因') });
    }
  }, [isCancelled, onChanged, settle, waitForModel]);

  const startRecommended = useCallback((): void => {
    if (cancelRequested.current) return;
    void runChain();
  }, [runChain]);

  return { phase, startRecommended, cancel };
}