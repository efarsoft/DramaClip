/** 项目级自动驾驶条：一条链的阶段进度、待处理原因与暂停/继续/终止。
 *
 * 纯展示 + 动作回调；轮询、CAS 与请求态在 useProductionChain / Host 层。
 * 终止是破坏性动作，必须二次确认；致命终态不提供无效的「继续」（状态机无出边）。
 */
import { Alert, Button, Popconfirm } from 'antd';
import { useState, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import {
  chainControls,
  describeChain,
  waitingPlanId,
  waitingReasonAction,
  type ChainControlAction,
  type ChainHeadline,
  type ChainWaitingItem,
  type ProductionChain,
  type WaitingActionKind,
} from './chainModel';

export interface AutopilotBarProps {
  chain: ProductionChain;
  actionPending: ChainControlAction | null;
  actionError: string;
  onAction: (action: ChainControlAction) => void;
  onDismissError: () => void;
  /** 待处理项带方案 id 时，「查看方案」回审查定位；未传则不显示深链。 */
  onLocatePlan?: (planId: string) => void;
  /** 引擎/预算/取材等无单一方案的原因，跳到对应处理入口；未传则只显示文案。 */
  onReasonAction?: (kind: WaitingActionKind) => void;
}

const ALERT_TYPE: Record<ChainHeadline['tone'], 'success' | 'info' | 'warning' | 'error'> = {
  processing: 'info',
  default: 'info',
  warning: 'warning',
  success: 'success',
  error: 'error',
};

function ChainActionButtons({
  chain,
  pending,
  onAction,
}: {
  chain: ProductionChain;
  pending: ChainControlAction | null;
  onAction: (action: ChainControlAction) => void;
}): ReactElement {
  const controls = chainControls(chain);
  const busy = pending !== null;
  return (
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      {controls.canPause && (
        <Button
          size="small"
          loading={pending === 'pause'}
          disabled={busy}
          onClick={() => { onAction('pause'); }}
        >
          暂停
        </Button>
      )}
      {controls.canResume && (
        <Button
          type="primary"
          size="small"
          loading={pending === 'resume'}
          disabled={busy}
          onClick={() => { onAction('resume'); }}
        >
          继续
        </Button>
      )}
      {controls.canCancel && (
        <Popconfirm
          title="终止自动出片？"
          description="终止后不再自动续跑；已生成的方案和成片都会保留。"
          okText="终止"
          cancelText="取消"
          okButtonProps={{ danger: true }}
          onConfirm={() => { onAction('cancel'); }}
        >
          <Button danger size="small" loading={pending === 'cancel'} disabled={busy}>
            终止
          </Button>
        </Popconfirm>
      )}
    </div>
  );
}

function WaitingDetails({
  waiting,
  onLocatePlan,
  onReasonAction,
}: {
  waiting: ChainWaitingItem[];
  onLocatePlan?: (planId: string) => void;
  onReasonAction?: (kind: WaitingActionKind) => void;
}): ReactElement {
  const [open, setOpen] = useState(true);
  return (
    <div>
      <Button
        type="text"
        size="small"
        aria-expanded={open}
        style={{ padding: 0, height: 'auto' }}
        onClick={() => { setOpen((value) => !value); }}
      >
        {open ? '收起处理明细' : `展开处理明细（${String(waiting.length)}）`}
      </Button>
      {open && (
        <ul style={{ margin: '6px 0 0', paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 4 }}>
          {waiting.map((item, index) => {
            const planId = waitingPlanId(item);
            const reasonAction = waitingReasonAction(item);
            const key = `${item.reason_code}-${planId ?? item.episode_id ?? `row-${String(index)}`}`;
            return (
              <li key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span>{item.message}</span>
                {planId !== null && onLocatePlan && (
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    onClick={() => { onLocatePlan(planId); }}
                  >
                    查看方案
                  </Button>
                )}
                {reasonAction !== null && onReasonAction && (
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    onClick={() => { onReasonAction(reasonAction.kind); }}
                  >
                    {reasonAction.label}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function AutopilotBar({
  chain,
  actionPending,
  actionError,
  onAction,
  onDismissError,
  onLocatePlan,
  onReasonAction,
}: AutopilotBarProps): ReactElement {
  const headline = describeChain(chain);
  const waitingCount = chain.waiting.length;
  const showFatalHint = chain.status === 'failed_fatal' && waitingCount === 0;

  const title = (
    <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'baseline', gap: 8 }}>
      <strong>{headline.title}</strong>
      {headline.detail !== null && (
        <span style={{ color: tokens.textSecondary, fontSize: tokens.text.meta.size }}>
          {headline.detail}
        </span>
      )}
    </span>
  );

  const hasDescription = waitingCount > 0 || showFatalHint || actionError !== '';
  const description = hasDescription ? (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {actionError !== '' && (
        <Alert
          type="error"
          showIcon
          title={actionError}
          closable={{ onClose: onDismissError }}
        />
      )}
      {waitingCount > 0 && (
        <WaitingDetails
          waiting={chain.waiting}
          onLocatePlan={onLocatePlan}
          onReasonAction={onReasonAction}
        />
      )}
      {showFatalHint && (
        <span style={{ color: tokens.textSecondary }}>
          可在作业中心与成片记录查看失败原因，处理后重新发起。
        </span>
      )}
    </div>
  ) : null;

  return (
    <Alert
      data-testid="autopilot-bar"
      type={ALERT_TYPE[headline.tone]}
      showIcon
      title={title}
      description={description}
      action={<ChainActionButtons chain={chain} pending={actionPending} onAction={onAction} />}
    />
  );
}
