/** 没有活跃自动链时的项目级入口：首次授权后启动导入即走编排，已授权则一键开始。 */
import { Alert, Button } from 'antd';
import { useEffect, useState, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { AutopilotGrantModal } from './AutopilotGrantModal';
import {
  clampBatchCap,
  readAutoExportGranted,
  readBatchCap,
  writeAutoExportGranted,
  writeBatchCap,
} from '../narration/autoExportPrefs';

export interface AutopilotStartBarProps {
  projectId: string;
  starting: boolean;
  startError: string;
  onStart: (batchCap: number) => Promise<boolean>;
  onDismissError: () => void;
}

export function AutopilotStartBar({
  projectId,
  starting,
  startError,
  onStart,
  onDismissError,
}: AutopilotStartBarProps): ReactElement {
  const [grantOpen, setGrantOpen] = useState(false);
  const [cap, setCap] = useState(() => readBatchCap(projectId));
  const [remember, setRemember] = useState(true);

  useEffect(() => {
    setCap(readBatchCap(projectId));
  }, [projectId]);

  const beginWithCap = (batchCap: number): void => {
    void onStart(clampBatchCap(batchCap));
  };

  const handlePrimary = (): void => {
    const savedCap = readBatchCap(projectId);
    setCap(savedCap);
    if (readAutoExportGranted(projectId)) {
      beginWithCap(savedCap);
      return;
    }
    setRemember(true);
    setGrantOpen(true);
  };

  const handleGrantOk = (): void => {
    const clamped = writeBatchCap(projectId, cap);
    if (remember) writeAutoExportGranted(projectId);
    setGrantOpen(false);
    beginWithCap(clamped);
  };

  return (
    <>
      <Alert
        data-testid="autopilot-start-bar"
        type="info"
        showIcon
        title={
          <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 8, alignItems: 'baseline' }}>
            <strong>开启自动出片</strong>
            <span style={{ color: tokens.textSecondary, fontSize: tokens.text.meta.size }}>
              自动分析、规划并连续提交配音渲染；只在需要你决定或出现硬阻断时停下。
            </span>
          </span>
        }
        description={
          startError !== '' ? (
            <Alert
              type="error"
              showIcon
              title={startError}
              closable={{ onClose: onDismissError }}
            />
          ) : null
        }
        action={
          <Button
            type="primary"
            size="small"
            loading={starting}
            onClick={handlePrimary}
          >
            开启
          </Button>
        }
      />
      <AutopilotGrantModal
        open={grantOpen}
        pendingCap={cap}
        rememberGrant={remember}
        submitting={starting}
        onCapChange={setCap}
        onRememberChange={setRemember}
        onOk={handleGrantOk}
        onCancel={() => { setGrantOpen(false); }}
      />
    </>
  );
}
