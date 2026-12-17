/** 配乐能力状态：由 audio.cpp 统一提供，不再安装独立 music-venv。 */
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import type { BgmRuntimeStatus } from '@dramaclip/protocol';
import { bgmApi } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { tokens } from '../../styles/theme';
import { errorText } from './errorText';

export function MusicRuntimeSlot(): ReactElement {
  const serviceState = useUiStore((state) => state.serviceState);
  const [runtime, setRuntime] = useState<BgmRuntimeStatus | null>(null);
  const [problem, setProblem] = useState('');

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

  if (runtime === null) {
    return (
      <Box tone="unknown">
        <span>{problem === '' ? '配乐运行时状态检测中…' : `配乐运行时状态未知：${problem}`}</span>
        {problem !== '' && <button type="button" onClick={() => { void refresh().catch(() => undefined); }}>重试探测</button>}
      </Box>
    );
  }
  if (runtime.installed) {
    return <Box tone="ok"><span>配乐运行时已就绪（audio.cpp）</span></Box>;
  }
  return (
    <Box tone="warning">
      <span>配乐运行时未安装（由 audio.cpp 统一提供）</span>
      <a href="#/engines/runtime">去安装 audio.cpp</a>
      {problem !== '' && <span className="error">{problem}</span>}
    </Box>
  );
}

function Box({
  tone,
  children,
}: {
  tone: 'ok' | 'warning' | 'unknown';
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
