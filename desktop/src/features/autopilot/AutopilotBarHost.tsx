/** 自动驾驶条的项目级接线：轮询当前链、执行控制动作、待处理方案深链回审查。 */
import type { ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { dramaReviewPath } from '../../app/routes';
import { AutopilotBar } from './AutopilotBar';
import { useProductionChain } from './useProductionChain';

export function AutopilotBarHost({ projectId }: { projectId: string }): ReactElement | null {
  const navigate = useNavigate();
  const controller = useProductionChain(projectId);

  if (controller.chain === null) return null;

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
