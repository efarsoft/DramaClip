/** audio.cpp / llama.cpp 运行时安装槽的共用展示：进度、已装换档、缺失下载与离线导入。 */
import type { ReactElement } from 'react';
import { DownloadOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Progress } from 'antd';
import { tokens, layout } from '../../styles/theme';
import { NETDISK_LINKS } from './netdiskLinks';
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

/** 已安装态：用成功软底（与缺失/警示的黄底区分），否则「绿色已安装文字 + 黄底」像告警。 */
const INSTALLED_BOX = {
  ...SLOT_BOX,
  background: tokens.successSoft,
} as const;

const HINT_STYLE = {
  marginTop: 2,
  fontSize: tokens.text.badge.size,
  lineHeight: 1.5,
  color: tokens.textSecondary,
} as const;

function NetdiskLinks(): ReactElement {
  return (
    <span style={HINT_STYLE}>
      离线包网盘：
      {NETDISK_LINKS.map((item, index) => (
        <span key={item.label}>
          {index > 0 ? ' · ' : ''}
          <a
            href={item.url}
            target="_blank"
            rel="noreferrer"
            style={{ color: tokens.colorPrimary }}
          >
            {item.label}
          </a>
          {item.code !== undefined ? `（提取码 ${item.code}）` : ''}
        </span>
      ))}
    </span>
  );
}

/** 离线包选哪个：按本机目标变体拼出网盘目录与需下载归档，避免用户猜档位。 */
function packageHintText<V extends string>(
  state: RuntimeInstallState<V>,
  copy: RuntimeSlotCopy,
  label: (variant: string) => string,
): string {
  const target = state.recommendedVariant || state.variant;
  if (target === '') return '离线包按「组件 / 变体」分目录；导入时选与本机匹配的变体目录。';
  const dir = [copy.componentDir, target].join(' / ');
  const files =
    state.targetFiles.length > 0
      ? `（需下载 ${state.targetFiles.join('、')} 与 manifest.json）`
      : '';
  return `本机应装 ${label(target)} 档 · 网盘目录 ${dir}${files}；导入时选这一层目录`;
}

export interface RuntimeSlotCopy {
  /** 状态句中的运行时称呼，如「语音运行时」「视觉推理运行时」。 */
  displayName: string;
  /** 网盘目录第一层的组件目录名（audio.cpp / llama.cpp）。 */
  componentDir: string;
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

/** 已安装槽：换档/升级 + 离线导入 + 换装 CPU 兼容版。 */
function InstalledSlot<V extends string>({
  state,
  copy,
  cpuVariant,
}: {
  state: RuntimeInstallState<V>;
  copy: RuntimeSlotCopy;
  cpuVariant: V;
}): ReactElement {
  const label = (variant: string): string => variantLabel(copy.variantLabels, variant);
  const canChange =
    state.variant !== '' && state.recommendedVariant !== '' && state.recommendedVariant !== state.variant;
  const canUpgrade = canChange && state.variant === 'cpu';
  return (
    <div style={INSTALLED_BOX}>
      <span style={{ flex: 1, display: 'flex', flexDirection: 'column' }}>
        <span style={{ color: canChange ? tokens.colorWarning : tokens.colorSuccess }}>
          {canUpgrade
            ? `${copy.displayName}已安装（内置 CPU 基础版），可升级到 ${label(state.recommendedVariant)} 加速`
            : canChange
              ? `${copy.displayName}已安装（${label(state.variant)}），可切换到 ${label(state.recommendedVariant)}`
              : `${copy.displayName}已安装（${label(state.variant)}）`}
          {state.problem !== '' ? `；${state.problem}` : ''}
        </span>
        <span style={HINT_STYLE}>{packageHintText(state, copy, label)}</span>
        <NetdiskLinks />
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
          {canUpgrade ? `升级到 ${label(state.recommendedVariant)}` : `切换到 ${label(state.recommendedVariant)}`}
        </Button>
      )}
      {/* 已装也要能离线导入：网盘下完/想修复现有运行时，不必先删装或走下载链。 */}
      <Button size="small" loading={state.importing} disabled={state.busy} onClick={state.importLocal}>
        从本地离线包导入
      </Button>
      {state.variant !== '' && state.variant !== 'cpu' && (
        <Popconfirm
          title="换装 CPU 兼容版？"
          description={`当前 GPU 变体若在本机崩溃、提示非法指令或驱动/入口缺失，可改用官方 CPU 构建：会重新下载并替换当前运行时，${copy.cpuSlowHint}。`}
          okText="换装 CPU 版"
          cancelText="取消"
          disabled={state.busy || state.importing}
          onConfirm={() => { state.install(cpuVariant); }}
        >
          <Button size="small" type="link" loading={state.busy} disabled={state.importing}>
            CPU 兼容版
          </Button>
        </Popconfirm>
      )}
    </div>
  );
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
    if (!showInstalled) return null;
    return <InstalledSlot state={state} copy={copy} cpuVariant={cpuVariant} />;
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
        <span style={HINT_STYLE}>{packageHintText(state, copy, label)}</span>
        <NetdiskLinks />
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
