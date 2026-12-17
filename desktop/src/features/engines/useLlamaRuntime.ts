/** llama.cpp 运行时状态：查询安装状态、启动安装作业并轮询进度。 */
import { App as AntdApp } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { jobsApi, llamaRuntimeApi, pickFolder } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { errorText } from './errorText';

export interface LlamaRuntimeState {
  /** null 表示探测中或探测失败。 */
  readonly installed: boolean | null;
  /** 已安装时的变体；未安装或手动放置为空串。 */
  readonly variant: string;
  /** 本机显卡对应的推荐变体；空串表示探测不到。 */
  readonly recommendedVariant: string;
  readonly jobId: string;
  readonly progress: number;
  readonly stage: string;
  readonly busy: boolean;
  readonly importing: boolean;
  readonly problem: string;
  readonly install: () => void;
  readonly importLocal: () => void;
  readonly retryProbe: () => void;
}

export function useLlamaRuntime(): LlamaRuntimeState {
  const { message } = AntdApp.useApp();
  const serviceState = useUiStore((state) => state.serviceState);
  const [installed, setInstalled] = useState<boolean | null>(null);
  const [variant, setVariant] = useState('');
  const [recommendedVariant, setRecommendedVariant] = useState('');
  const [jobId, setJobId] = useState('');
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState('');
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [problem, setProblem] = useState('');

  const refresh = useCallback(async (): Promise<void> => {
    const state = await llamaRuntimeApi.status();
    setInstalled(state.installed);
    setVariant(state.variant);
    setRecommendedVariant(state.recommended_variant ?? '');
    setProblem('');
  }, []);

  useEffect(() => {
    if (serviceState === 'ready') {
      void refresh().catch((error: unknown) => {
        setInstalled(null);
        setProblem(errorText(error, '服务端未给出原因'));
      });
    }
  }, [refresh, serviceState]);

  useEffect(() => {
    if (jobId === '') return undefined;
    const poll = (): void => {
      jobsApi
        .get(jobId)
        .then(({ job }) => {
          setProgress(job.progress);
          setStage(job.label ?? '');
          if (job.status === 'completed') {
            setJobId('');
            message.success('llama.cpp 运行时就绪');
            void refresh();
          } else if (job.status === 'failed') {
            setJobId('');
            setProblem(`安装失败：${job.error ?? '服务端未给出原因'}`);
          } else if (job.status === 'cancelled') {
            setJobId('');
            setProblem('安装已取消');
          }
        })
        .catch(() => undefined);
    };
    poll();
    const timer = setInterval(poll, 3000);
    return () => {
      clearInterval(timer);
    };
  }, [jobId, message, refresh]);

  const install = (): void => {
    setBusy(true);
    setProblem('');
    llamaRuntimeApi
      .install()
      .then(({ job_id }) => {
        setJobId(job_id);
      })
      .catch((error: unknown) => {
        setProblem(`启动安装失败：${errorText(error, '服务端未给出原因')}`);
      })
      .finally(() => {
        setBusy(false);
      });
  };

  const importLocal = (): void => {
    setProblem('');
    pickFolder()
      .then((folder) => {
        if (folder === null) return undefined;
        setImporting(true);
        return llamaRuntimeApi.importLocal(folder).then((result) => {
          setInstalled(true);
          setVariant(result.variant);
          message.success(`llama.cpp 运行时就绪（${result.variant} · ${result.tag}）`);
          void refresh().catch(() => undefined);
          return undefined;
        });
      })
      .catch((error: unknown) => {
        setProblem(`本地导入失败：${errorText(error, '服务端未给出原因')}`);
      })
      .finally(() => {
        setImporting(false);
      });
  };

  const retryProbe = (): void => {
    void refresh().catch((error: unknown) => {
      setProblem(errorText(error, '服务端未给出原因'));
    });
  };

  return {
    installed, variant, recommendedVariant, jobId, progress, stage, busy, importing, problem,
    install, importLocal, retryProbe,
  };
}
