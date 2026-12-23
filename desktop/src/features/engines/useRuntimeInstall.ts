/** audio.cpp / llama.cpp 运行时共用的安装状态、作业轮询与离线导入逻辑。 */
import { App as AntdApp } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import {
  jobsApi,
  pickFolder,
  type RuntimeApi,
  type RuntimeImportResult,
} from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { errorText } from './errorText';

export interface RuntimeInstallState<V extends string> {
  /** null 表示探测中或探测失败。 */
  readonly installed: boolean | null;
  readonly variant: string;
  readonly recommendedVariant: string;
  /** 本机目标变体的版本号与需下载归档（网盘/离线包提示）；旧后端为空。 */
  readonly targetVersion: string;
  readonly targetFiles: readonly string[];
  readonly jobId: string;
  readonly progress: number;
  readonly stage: string;
  readonly busy: boolean;
  readonly importing: boolean;
  readonly problem: string;
  /** 不传 variant 时按显卡自动选档；传具体档用于手动升级/换档/换装 CPU。 */
  readonly install: (variant?: V) => void;
  readonly importLocal: () => void;
  readonly retryProbe: () => void;
}

export function useRuntimeInstall<V extends string>(
  api: RuntimeApi<V>,
  readyLabel: string,
): RuntimeInstallState<V> {
  const { message } = AntdApp.useApp();
  const serviceState = useUiStore((state) => state.serviceState);
  const [installed, setInstalled] = useState<boolean | null>(null);
  const [variant, setVariant] = useState('');
  const [recommendedVariant, setRecommendedVariant] = useState('');
  const [targetVersion, setTargetVersion] = useState('');
  const [targetFiles, setTargetFiles] = useState<readonly string[]>([]);
  const [jobId, setJobId] = useState('');
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState('');
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [problem, setProblem] = useState('');

  const refresh = useCallback(async (): Promise<void> => {
    const state = await api.status();
    setInstalled(state.installed);
    setVariant(state.variant);
    setRecommendedVariant(state.recommended_variant ?? '');
    setTargetVersion(state.target_version ?? '');
    setTargetFiles(state.target_files ?? []);
    setProblem('');
  }, [api]);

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
            message.success(`${readyLabel}就绪`);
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
  }, [jobId, message, refresh, readyLabel]);

  const install = (nextVariant?: V): void => {
    setBusy(true);
    setProblem('');
    api
      .install(nextVariant)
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
        return api.importLocal(folder).then((result: RuntimeImportResult) => {
          setInstalled(true);
          setVariant(result.variant);
          message.success(`${readyLabel}就绪（${result.variant} · ${result.tag}）`);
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
    installed, variant, recommendedVariant, targetVersion, targetFiles, jobId, progress, stage, busy, importing, problem,
    install, importLocal, retryProbe,
  };
}
