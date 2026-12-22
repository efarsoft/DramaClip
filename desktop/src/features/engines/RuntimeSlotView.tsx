/** audio.cpp / llama.cpp 运行时安装槽的共用展示：进度、已装换档、缺失下载与离线导入。 */
import type { ReactElement } from 'react';
import { DownloadOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Progress } from 'antd';
import { tokens, layout } from '../../styles/theme';
import type { RuntimeInstallState } from './useRuntimeInstall';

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

export interface RuntimeSlotCopy {
  /** 状态句中的运行时称呼，如「语音运行时」「视觉推理运行时」。 */
  displayName: string;
  /** 缺失提示括号内的业务说明（依赖面 + 内置 CPU 基础版说明）。 */
  missingDetail: string;
  /** CPU 换装确认框中描述速度代价的短句。 */
  cpuSlowHint: string;
  /** 变体键 → 用户能认的后端名。 */
  variantLabels: Record<string, string>;
}

function variantLabel(labels: Record<string, string>, variant: string): string {
  return labels[variant] ?? (variant === '' ? '手动放置' : variant);
}

export function RuntimeSlotView<V extends string>({
  state,
  copy,
  cpuVariant,
  showInstalled = false,
}: {
  state: RuntimeInstallState<V>;
  copy: RuntimeSlotCopy;
  /** 崩溃兼容换装的 CPU 变体键（由具体运行时类型约束为合法变体）。 */
  cpuVariant: V;
  showInstalled?: boolean;
}): ReactElement | null {
  const label = (variant: string): string => variantLabel(copy.variantLabels, variant);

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
            ? `${copy.displayName}已安装（内置 CPU 基础版），可升级到 ${label(state.recommendedVariant)} 加速`
            : canChange
              ? `${copy.displayName}已安装（${label(state.variant)}），可切换到 ${label(state.recommendedVariant)}`
              : `${copy.displayName}已安装（${label(state.variant)}）`}
          {state.problem !== '' ? `；${state.problem}` : ''}
        </span>
        {canChange && (
          <Button
            size="small"
            type="primary"
            icon={<DownloadOutlined />}
            loading={state.busy}
            disabled={state.importing}
            onClick={() => { state.install(); }}
          >
            {canUpgrade
              ? `升级到 ${label(state.recommendedVariant)}`
              : `切换到 ${label(state.recommendedVariant)}`}
          </Button>
        )}
        {state.variant !== '' && state.variant !== 'cpu' && (
          <Popconfirm
            title="换装 CPU 兼容版？"
            description={`当前 GPU 变体若在本机崩溃、提示非法指令或驱动/入口缺失，可改用官方 CPU 构建：会重新下载并替换当前运行时，${copy.cpuSlowHint}。`}
            okText="换装 CPU 版"
            cancelText="取消"
            disabled={state.busy || state.importing}
            onConfirm={() => { state.install(cpuVariant); }}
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
          {`${copy.displayName}状态未知：探测失败（${state.problem}）`}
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
          {`${copy.displayName}缺失（${copy.missingDetail}）`}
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
        onClick={() => { state.install(); }}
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
