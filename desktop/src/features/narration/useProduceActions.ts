/**
 * 成片页三类提交动作的收敛点：勾选提交、一键选优、批量自动导出。
 * 三者共用同一个 ExportQueue（提交态、拒绝回执、作业抽屉守望），成功入队后才触发跳转。
 */
import { useCallback, useMemo } from 'react';
import type { NarrationPlan } from '@dramaclip/protocol';
import { quickCutCandidateIds } from './planCards';
import { useAutoBatch, type AutoBatchAction } from './useAutoBatch';
import type { ExportQueue } from './useExportQueue';

export interface ProduceActions {
  /** 一键 / 自动批量共用的前端可出片候选顺序；最终准入仍由服务端裁决。 */
  quickIds: string[];
  submitPicked: () => Promise<void>;
  submitQuick: () => Promise<void>;
  autoBatch: AutoBatchAction;
}

export function useProduceActions(
  projectId: string,
  plans: readonly NarrationPlan[],
  picked: readonly string[],
  queue: ExportQueue,
  onExportSubmitted?: () => void,
): ProduceActions {
  const quickIds = useMemo(() => quickCutCandidateIds(plans), [plans]);

  const submitPicked = useCallback(async (): Promise<void> => {
    if (await queue.run([...picked])) onExportSubmitted?.();
  }, [queue, picked, onExportSubmitted]);

  const submitQuick = useCallback(async (): Promise<void> => {
    if (await queue.runQuick(projectId, quickIds)) onExportSubmitted?.();
  }, [queue, projectId, quickIds, onExportSubmitted]);

  const autoBatch = useAutoBatch(
    projectId,
    quickIds,
    queue.submitting,
    queue.runAutoBatch,
    onExportSubmitted,
  );

  return { quickIds, submitPicked, submitQuick, autoBatch };
}
