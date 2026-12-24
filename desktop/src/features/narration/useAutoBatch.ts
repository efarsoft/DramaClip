/**
 * 批量自动导出的授权与上限状态（实施方案 §3.7.5 决策一）。
 *
 * 首次开启只做一次轻量确认并可在本项目记住；已授权后点击直接提交。真正的预算硬顶、
 * 音色/内容守卫与致命即停都在服务端，这里只持有「是否再问一次」和每批条数偏好。
 */
import { useCallback, useEffect, useState } from 'react';
import {
  DEFAULT_AUTO_BATCH_CAP,
  readAutoExportGranted,
  readBatchCap,
  writeAutoExportGranted,
  writeBatchCap,
} from './autoExportPrefs';

export interface AutoBatchAction {
  cap: number;
  grantOpen: boolean;
  rememberGrant: boolean;
  pendingCap: number;
  setRememberGrant: (remember: boolean) => void;
  setPendingCap: (cap: number) => void;
  request: () => void;
  confirm: () => Promise<void>;
  cancel: () => void;
  changeCap: (next: number | null) => void;
}

export function useAutoBatch(
  projectId: string,
  candidateIds: readonly string[],
  submitting: boolean,
  runAutoBatch: (projectId: string, planIds: string[], maxExports: number) => Promise<boolean>,
  onAccepted?: () => void,
): AutoBatchAction {
  const [cap, setCap] = useState<number>(() => readBatchCap(projectId));
  const [grantOpen, setGrantOpen] = useState(false);
  const [rememberGrant, setRememberGrant] = useState(true);
  const [pendingCap, setPendingCap] = useState(cap);

  useEffect(() => {
    setCap(readBatchCap(projectId));
  }, [projectId]);

  const runBatch = useCallback(
    async (limit: number): Promise<void> => {
      const accepted = await runAutoBatch(projectId, [...candidateIds], limit);
      if (accepted) onAccepted?.();
    },
    [projectId, candidateIds, runAutoBatch, onAccepted],
  );

  const request = useCallback((): void => {
    if (!projectId || candidateIds.length === 0 || submitting) return;
    if (readAutoExportGranted(projectId)) {
      void runBatch(cap);
      return;
    }
    setPendingCap(cap);
    setRememberGrant(true);
    setGrantOpen(true);
  }, [projectId, candidateIds.length, submitting, cap, runBatch]);

  const confirm = useCallback(async (): Promise<void> => {
    const effectiveCap = writeBatchCap(projectId, pendingCap);
    setCap(effectiveCap);
    if (rememberGrant) writeAutoExportGranted(projectId);
    setGrantOpen(false);
    await runBatch(effectiveCap);
  }, [projectId, pendingCap, rememberGrant, runBatch]);

  const cancel = useCallback((): void => {
    setGrantOpen(false);
  }, []);

  const changeCap = useCallback(
    (next: number | null): void => {
      setCap(writeBatchCap(projectId, next ?? DEFAULT_AUTO_BATCH_CAP));
    },
    [projectId],
  );

  return {
    cap,
    grantOpen,
    rememberGrant,
    pendingCap,
    setRememberGrant,
    setPendingCap,
    request,
    confirm,
    cancel,
    changeCap,
  };
}
