/** 自动驾驶条的项目级接线：轮询当前链、执行控制动作、待处理方案深链回审查。 */
import type { ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { dramaReviewPath, dramaTabPath } from '../../app/routes';
import { AutopilotBar } from './AutopilotBar';
import { AutopilotStartBar } from './AutopilotStartBar';
import { useProductionChain } from './useProductionChain';
import type { WaitingActionKind } from './chainModel';

export interface AutopilotBarHostProps {
  projectId: string;
  /** 项目集数；为 0 时不展示启动入口，避免空项目建立无素材可推进的链。 */
  episodeCount?: number;
}

export function AutopilotBarHost({
  projectId,
  episodeCount = 0,
}: AutopilotBarHostProps): ReactElement | null {
  const navigate = useNavigate();
  const controller = useProductionChain(projectId);

  if (controller.loading) return null;

  if (controller.chain !== null) {
    const handleReasonAction = (kind: WaitingActionKind): void => {
      switch (kind) {
        case 'asrEngine':
          void navigate('/engines/asr');
          break;
        case 'ttsEngine':
          void navigate('/engines/tts');
          break;
        case 'autopilotBudget':
          void navigate('/settings#sec-autopilot');
          break;
        case 'analysis':
          void navigate(dramaTabPath(projectId, 'analysis'));
          break;
        case 'planning':
          void navigate(dramaTabPath(projectId, 'planning'));
          break;
      }
    };
    return (
      <AutopilotBar
        key={controller.chain.id}
        chain={controller.chain}
        actionPending={controller.actionPending}
        actionError={controller.actionError}
        onAction={(action) => { void controller.act(action); }}
        onDismissError={controller.clearActionError}
        onLocatePlan={(planId) => {
          void navigate(dramaReviewPath(projectId, planId));
        }}
        onReasonAction={handleReasonAction}
      />
    );
  }

  if (episodeCount <= 0) return null;

  return (
    <AutopilotStartBar
      projectId={projectId}
      starting={controller.starting}
      startError={controller.startError}
      onStart={controller.start}
      onDismissError={controller.clearStartError}
    />
  );
}
