/** 配乐运行环境（ACE-Step）统一安装槽：只在运行环境页出现，业务页只给落点。 */
import { App as AntdApp } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import type { BgmRuntimeStatus } from '@dramaclip/protocol';
import { bgmApi, jobsApi, musicRuntimeApi } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { tokens } from '../../styles/theme';
import { errorText } from './errorText';

export function MusicRuntimeSlot(): ReactElement {
  const { message } = AntdApp.useApp();
  const serviceState = useUiStore((state) => state.serviceState);
  const [runtime, setRuntime] = useState<BgmRuntimeStatus | null>(null);
  const [problem, setProblem] = useState('');
  const [jobId, setJobId] = useState('');
  const [progress, setProgress] = useState(0);
  const [stage, setStage] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async (): Promise<void> => {
    const next = await bgmApi.runtimeStatus();
    setRuntime(next);
    setProblem('');
  }, []);

  useEffect(() => {
    if (serviceState === 'ready') {
      void refresh().catch((error: unknown) => {
        setRuntime(null);
        setProblem(errorText(error, '服务端未给出原因'));
      });
    }
  }, [refresh, serviceState]);

  useEffect(() => {
    if (jobId === '') return undefined;
    const poll = (): void => {
      void jobsApi.get(jobId).then(({ job }) => {
        setProgress(job.progress);
        setStage(job.label ?? '');
        if (job.status === 'completed') {
          setJobId('');
          message.success('配乐运行环境就绪');
          void refresh();
        } else if (job.status === 'failed') {
          setJobId('');
          setProblem(`安装失败：${job.error ?? '服务端未给出原因'}`);
        } else if (job.status === 'cancelled') {
          setJobId('');
          setProblem('安装已取消');
        }
      }).catch(() => undefined);
    };
    poll();
    const timer = setInterval(poll, 3000);
    return () => { clearInterval(timer); };
  }, [jobId, message, refresh]);

  const install = (): void => {
    setBusy(true);
    setProblem('');
    void musicRuntimeApi.install().then(({ job_id }) => {
      setJobId(job_id);
    }).catch((error: unknown) => {
      setProblem(`启动安装失败：${errorText(error, '服务端未给出原因')}`);
    }).finally(() => { setBusy(false); });
  };

  if (jobId !== '') {
    return <Box tone="normal"><span>{stage || '准备中…'}</span><span>{Math.round(progress)}%</span></Box>;
  }
  if (runtime === null) {
    return (
      <Box tone="unknown">
        <span>{problem === '' ? '配乐运行环境状态检测中…' : `配乐运行环境状态未知：${problem}`}</span>
        {problem !== '' && <button type="button" onClick={() => { void refresh().catch(() => undefined); }}>重试探测</button>}
      </Box>
    );
  }
  if (runtime.installed) {
    const backend = runtime.torch_variant === 'audio.cpp' ? 'audio.cpp' : `torch ${runtime.torch_variant}`;
    return <Box tone="ok"><span>{`配乐运行环境已就绪（${backend}）`}</span></Box>;
  }
  return (
    <Box tone="warning">
      <span>配乐运行环境未安装（ACE-Step 本地生成需要，首次约 3–6GB；只用云端 Fun-Music 可跳过）</span>
      {problem !== '' && <span className="error">{problem}</span>}
      <button type="button" disabled={busy} onClick={install}>
        {busy ? '提交中…' : problem === '' ? '安装运行环境' : '重试安装'}
      </button>
    </Box>
  );
}

function Box({
  tone,
  children,
}: {
  tone: 'ok' | 'warning' | 'unknown' | 'normal';
  children: React.ReactNode;
}): ReactElement {
  const color = tone === 'ok' ? tokens.colorSuccess : tone === 'warning' ? tokens.colorWarning : tokens.textSecondary;
  return (
    <div
      style={{
        display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap',
        padding: `${tokens.spaceSm} ${tokens.spaceMd}`, borderRadius: tokens.radiusControl,
        border: `1px solid ${tokens.border}`, background: tokens.bgContainer,
        fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color,
      }}
    >
      {children}
    </div>
  );
}
