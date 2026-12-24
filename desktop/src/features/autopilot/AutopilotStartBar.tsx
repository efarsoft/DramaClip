/** 没有活跃自动链时的项目级入口：首次授权后启动导入即走编排，已授权则一键开始。 */
import { Alert, Button } from 'antd';
import { useEffect, useMemo, useState, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { useModeCards } from '../../components/modeMeta';
import { settingsApi } from '../../services/client';
import { AutopilotGrantModal } from './AutopilotGrantModal';
import {
  clampBatchCap,
  readAutoExportGranted,
  readBatchCap,
  writeAutoExportGranted,
  writeBatchCap,
} from '../narration/autoExportPrefs';
import {
  readPlanScope,
  writePlanScope,
  type PlanScope,
} from './planScopePrefs';

export interface AutopilotStartBarProps {
  projectId: string;
  starting: boolean;
  startError: string;
  onStart: (batchCap: number, plan: PlanScope) => Promise<boolean>;
  onDismissError: () => void;
}

export function AutopilotStartBar({
  projectId,
  starting,
  startError,
  onStart,
  onDismissError,
}: AutopilotStartBarProps): ReactElement {
  const cards = useModeCards();
  const modeOptions = useMemo(
    () => cards.filter((card) => !card.hidden).map((card) => ({
      value: card.mode,
      label: card.label,
    })),
    [cards],
  );
  const availableModes = useMemo(
    () => modeOptions.map((item) => item.value),
    [modeOptions],
  );

  const [grantOpen, setGrantOpen] = useState(false);
  const [cap, setCap] = useState(() => readBatchCap(projectId));
  const [plan, setPlan] = useState<PlanScope>(() => readPlanScope(projectId, availableModes));
  const [remember, setRemember] = useState(true);
  const [syncDefault, setSyncDefault] = useState(false);

  useEffect(() => {
    setCap(readBatchCap(projectId));
    setPlan(readPlanScope(projectId, availableModes));
  }, [projectId, availableModes]);

  const begin = (batchCap: number, scope: PlanScope): void => {
    void onStart(clampBatchCap(batchCap), scope);
  };

  const handlePrimary = (): void => {
    const savedCap = readBatchCap(projectId);
    const savedPlan = readPlanScope(projectId, availableModes);
    setCap(savedCap);
    setPlan(savedPlan);
    setSyncDefault(false);
    // 已授权且仍有可选模式时一键直启；模式被全部隐藏等异常落回弹窗给出原因。
    if (readAutoExportGranted(projectId) && savedPlan.modes.length > 0) {
      begin(savedCap, savedPlan);
      return;
    }
    setGrantOpen(true);
  };

  const persistGlobalDefault = (scope: PlanScope): void => {
    if (!syncDefault) return;
    void settingsApi
      .update({
        'autopilot.default_plan_enabled': 'true',
        'autopilot.default_plan_modes': scope.modes.join(','),
        'autopilot.default_plan_k': String(scope.k),
      })
      .catch(() => {
        // 全局默认仅影响之后新导入的链；失败不阻断本次启动，本链已携带同一规模快照。
      });
  };

  const handleGrantOk = (): void => {
    const clampedCap = writeBatchCap(projectId, cap);
    const clampedPlan = writePlanScope(projectId, plan);
    if (remember) writeAutoExportGranted(projectId);
    persistGlobalDefault(clampedPlan);
    setGrantOpen(false);
    begin(clampedCap, clampedPlan);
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
        modeOptions={modeOptions}
        pendingModes={plan.modes}
        pendingK={plan.k}
        syncAsDefault={syncDefault}
        onCapChange={setCap}
        onRememberChange={setRemember}
        onModesChange={(modes) => { setPlan((prev) => ({ ...prev, modes })); }}
        onKChange={(k) => { setPlan((prev) => ({ ...prev, k })); }}
        onSyncAsDefaultChange={setSyncDefault}
        onOk={handleGrantOk}
        onCancel={() => { setGrantOpen(false); }}
      />
    </>
  );
}
