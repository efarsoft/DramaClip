/** 质量门强制导出确认：列清未达标/未测原因，原因可选留痕；不绕过坏片硬伤。 */
import { Alert, Input, Modal } from 'antd';
import { useState } from 'react';
import type { NarrationPlan } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';
import { planCardView } from './planCards';
import type { ExportQueue } from './useExportQueue';

export interface ForceExportState {
  open: boolean;
  plans: NarrationPlan[];
  reason: string;
  setReason: (value: string) => void;
  openForce: (ids: string[]) => void;
  cancelForce: () => void;
  confirmForce: () => Promise<void>;
}

/** 质量门强制导出的状态与提交：只放行用户确认过的方案，原因随提交写入服务日志。 */
export function useForceExport(
  plans: NarrationPlan[],
  queue: ExportQueue,
  onSubmitted?: () => void,
): ForceExportState {
  const [target, setTarget] = useState<string[] | null>(null);
  const [reason, setReason] = useState('');
  const forcePlans = target === null
    ? []
    : plans.filter((plan) => target.includes(plan.id));
  const openForce = (ids: string[]): void => {
    setReason('');
    setTarget(ids);
  };
  const cancelForce = (): void => {
    setTarget(null);
  };
  const confirmForce = async (): Promise<void> => {
    if (target === null) return;
    const ok = await queue.run(target, {
      forceQualityHold: true,
      overrideReason: reason.trim(),
    });
    if (ok) {
      setTarget(null);
      setReason('');
      onSubmitted?.();
    }
  };
  return {
    open: target !== null,
    plans: forcePlans,
    reason,
    setReason,
    openForce,
    cancelForce,
    confirmForce,
  };
}

export function ForceExportDialog({
  state,
  submitting,
}: {
  state: ForceExportState;
  submitting: boolean;
}): React.ReactElement {
  return (
    <ForceExportModal
      open={state.open}
      plans={state.plans}
      reason={state.reason}
      submitting={submitting}
      onReason={state.setReason}
      onCancel={state.cancelForce}
      onConfirm={() => { void state.confirmForce(); }}
    />
  );
}

export function ForceExportModal({
  open,
  plans,
  reason,
  submitting,
  onReason,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  plans: NarrationPlan[];
  reason: string;
  submitting: boolean;
  onReason: (value: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}): React.ReactElement {
  return (
    <Modal
      open={open}
      title="强制导出（已确认）"
      okText="确认强制导出"
      cancelText="取消"
      okButtonProps={{ danger: true }}
      confirmLoading={submitting}
      onOk={onConfirm}
      onCancel={onCancel}
      width={520}
    >
      <Alert
        type="warning"
        showIcon
        title="质量门未通过或未质检"
        description="强制导出不会绕过坏片硬伤；放行原因会写入服务日志，方便回查。"
      />
      <div style={{ marginTop: tokens.spaceMd, display: 'grid', gap: tokens.spaceSm }}>
        {plans.map((plan) => {
          const card = planCardView(plan);
          return (
            <div key={plan.id}>
              <strong>
                {`${modeLabel(plan.narration_mode)}${card.angle !== '' ? ` · ${card.angle}` : ''}`}
              </strong>
              <div
                style={{
                  color: tokens.colorWarning,
                  fontSize: tokens.text.meta.size,
                  lineHeight: tokens.text.meta.leading,
                }}
              >
                {card.gate}
              </div>
            </div>
          );
        })}
      </div>
      <Input.TextArea
        style={{ marginTop: tokens.spaceMd }}
        rows={2}
        maxLength={200}
        value={reason}
        disabled={submitting}
        placeholder="放行原因（可选，写入日志留痕）"
        onChange={(event) => { onReason(event.target.value); }}
      />
    </Modal>
  );
}
