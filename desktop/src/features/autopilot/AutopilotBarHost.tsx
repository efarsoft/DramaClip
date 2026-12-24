/** 自动驾驶条的项目级接线：轮询当前链、执行控制动作、待处理方案深链回审查。 */
import type { ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { dramaReviewPath } from '../../app/routes';
import { AutopilotBar } from './AutopilotBar';
import { AutopilotStartBar } from './AutopilotStartBar';
import { useProductionChain } from './useProductionChain';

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
