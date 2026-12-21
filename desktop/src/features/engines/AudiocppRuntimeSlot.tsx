/** audio.cpp 运行时安装槽：展示安装状态并支持下载。 */
import type { ReactElement } from 'react';
import { DownloadOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Progress } from 'antd';
import { tokens, layout } from '../../styles/theme';
import { useAudiocppRuntime } from './useAudiocppRuntime';

const SLOT_BOX = {
  display: 'flex',
  alignItems: 'center',
  gap: tokens.spaceMd,
  padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
  borderRadius: tokens.radiusControl,
  border: `1px solid ${tokens.border}`,
  background: tokens.warningSoft,
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

const VARIANT_LABELS: Record<string, string> = {
  cuda133: 'CUDA 13.3',
  cuda124: 'CUDA 12.4',
  vulkan: 'Vulkan',
  cpu: 'CPU',
};

function variantLabel(variant: string): string {
  return VARIANT_LABELS[variant] ?? (variant === '' ? '手动放置' : variant);
}

export function AudiocppRuntimeSlot({ showInstalled = false }: { showInstalled?: boolean }): ReactElement | null {
  const state = useAudiocppRuntime();
  if (state.jobId !== '') {
    return (
      <div style={SLOT_BOX}>
        <span style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: layout.stack.tight }}>
          <span style={{ color: tokens.textSecondary }}>{state.stage || '准备中…'}</span>
          <Progress percent={Math.round(state.progress)} size="small" showInfo={false} />
        </span>
      </div>
    );
  }
  if (state.installed === true) {
    const canChange =
      showInstalled && state.variant !== '' && state.recommendedVariant !== '' && state.recommendedVariant !== state.variant;
    const canUpgrade = canChange && state.variant === 'cpu';
    if (!showInstalled) return null;
    return (
      <div style={SLOT_BOX}>
        <span style={{ color: canChange ? tokens.colorWarning : tokens.colorSuccess, flex: 1 }}>
          {canUpgrade
            ? `语音运行时已安装（内置 CPU 基础版），可升级到 ${variantLabel(state.recommendedVariant)} 加速`
            : canChange
              ? `语音运行时已安装（${variantLabel(state.variant)}），可切换到 ${variantLabel(state.recommendedVariant)}`
              : `语音运行时已安装（${variantLabel(state.variant)}）`}
          {state.problem !== '' ? `；${state.problem}` : ''}
        </span>
        {canChange && (
          <Button
            size="small"
            type="primary"
            icon={<DownloadOutlined />}
            loading={state.busy}
            disabled={state.importing}
            onClick={() => state.install()}
          >
            {canUpgrade
              ? `升级到 ${variantLabel(state.recommendedVariant)}`
              : `切换到 ${variantLabel(state.recommendedVariant)}`}
          </Button>
        )}
        {showInstalled && state.variant !== '' && state.variant !== 'cpu' && (
          <Popconfirm
            title="换装 CPU 兼容版？"
            description="当前 GPU 变体若在本机崩溃、提示非法指令或驱动/入口缺失，可改用官方 CPU 构建：会重新下载并替换当前运行时，转写与合成速度较慢但兼容性最好。"
            okText="换装 CPU 版"
            cancelText="取消"
            disabled={state.busy || state.importing}
            onConfirm={() => state.install('cpu')}
          >
            <Button
              size="small"
              type="link"
              loading={state.busy}
              disabled={state.importing}
            >
              CPU 兼容版
            </Button>
          </Popconfirm>
        )}
      </div>
    );
  }
  if (state.installed === null) {
    if (state.problem === '') return null;
    return (
      <div style={SLOT_BOX}>
        <span style={{ color: tokens.colorWarning }}>
          {`语音运行时状态未知：探测失败（${state.problem}）`}
        </span>
        <Button size="small" style={{ marginLeft: 'auto' }} onClick={state.retryProbe}>
          重试探测
        </Button>
      </div>
    );
  }
  return (
    <div style={SLOT_BOX}>
      <span style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: layout.stack.tight }}>
        <span style={{ color: tokens.colorWarning }}>
          语音运行时缺失（安装包已内置 CPU 基础版，如被移除可重新下载：有显卡时下载 CUDA / Vulkan 加速档）
        </span>
        {state.problem !== '' && <span style={{ color: tokens.errorText }}>{state.problem}</span>}
      </span>
      <Button
        size="small"
        type="primary"
        icon={<DownloadOutlined />}
        loading={state.busy}
        disabled={state.importing}
        style={{ marginLeft: 'auto' }}
        onClick={() => state.install()}
      >
        {state.problem === '' ? '下载运行时' : '重试下载'}
      </Button>
      <Button
        size="small"
        loading={state.importing}
        disabled={state.busy}
        onClick={state.importLocal}
      >
        从本地离线包导入
      </Button>
    </div>
  );
}