/** 自动驾驶条的项目级接线：轮询当前链、执行控制动作、待处理方案深链回审查。 */
import { useEffect, useState, type ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { dramaExportsPath, dramaReviewPath, dramaTabPath } from '../../app/routes';
import { rpc } from '../../services/client';
import { AutopilotBar } from './AutopilotBar';
import { AutopilotStartBar } from './AutopilotStartBar';
import { GlobalPauseNotice } from './GlobalPauseNotice';
import { useProductionChain } from './useProductionChain';
import {
  isRunnableChain,
  parseSwitchValue,
  type WaitingActionKind,
} from './chainModel';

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
  const [globalPaused, setGlobalPaused] = useState(false);

  // 全局暂停是设置页写入的跨剧开关；从设置返回剧壳会重新挂载，挂载时读一次即可，
  // 不在这里建立第二条实时订阅。读取失败按未暂停处理，避免设置 RPC 异常时误报阻断。
  useEffect(() => {
    let alive = true;
    void rpc<Record<string, unknown>>('settings.get')
      .then((values) => {
        if (alive) {
          setGlobalPaused(parseSwitchValue(values['autopilot.global_pause']));
        }
      })
      .catch(() => {
        // 设置不可用时不改变默认展示，自动驾驶条仍按链自身状态工作。
      });
    return () => {
      alive = false;
    };
  }, [projectId]);

  if (controller.loading) return null;

  if (controller.chain !== null) {
    const chain = controller.chain;
    const pauseVisible = globalPaused && isRunnableChain(chain);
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
        case 'works':
          void navigate(dramaExportsPath(projectId));
          break;
      }
    };
    return (
      <>
        {pauseVisible && (
          <GlobalPauseNotice
            onOpenSettings={() => {
              void navigate('/settings#sec-autopilot');
            }}
          />
        )}
        <AutopilotBar
          key={chain.id}
          chain={chain}
          actionPending={controller.actionPending}
          actionError={controller.actionError}
          onAction={(action) => { void controller.act(action); }}
          onDismissError={controller.clearActionError}
          onLocatePlan={(planId) => {
            void navigate(dramaReviewPath(projectId, planId));
          }}
          onReasonAction={handleReasonAction}
        />
      </>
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
