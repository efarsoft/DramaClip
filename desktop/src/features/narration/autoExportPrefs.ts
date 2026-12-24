/**
 * 自动批量导出的本机项目偏好：首次授权是否记住、每批导出上限。
 *
 * 与剧库密度档同理走 localStorage：这是渲染层个人操作偏好，不是业务数据，
 * 换机或清缓存后重新确认一次即可。授权只代表「本项目连续提交前不再弹轻量确认」，
 * 不绕过服务端的预算硬顶、音色与内容守卫。
 */

const GRANT_KEY_PREFIX = 'dramaclip.auto-export.granted.';
const CAP_KEY_PREFIX = 'dramaclip.auto-export.cap.';

/** 方案决策一的保守初始值：每批最多 3 条。 */
export const DEFAULT_AUTO_BATCH_CAP = 3;
/** 与服务端 export.auto_batch 硬顶对齐，前端不允许填出更大的值。 */
export const MAX_AUTO_BATCH_CAP = 20;
const MIN_AUTO_BATCH_CAP = 1;

/** 任何脏值（非数字、越界、小数）都收敛到 [1,20] 内的整数；无法解析回落默认 3。 */
export function clampBatchCap(raw: unknown): number {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return DEFAULT_AUTO_BATCH_CAP;
  const floored = Math.floor(raw);
  if (floored < MIN_AUTO_BATCH_CAP) return MIN_AUTO_BATCH_CAP;
  if (floored > MAX_AUTO_BATCH_CAP) return MAX_AUTO_BATCH_CAP;
  return floored;
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // 配额满或隐私模式：本次会话内 state 仍生效，不打断导出。
  }
}

export function readAutoExportGranted(projectId: string): boolean {
  return Boolean(projectId) && readStorage(GRANT_KEY_PREFIX + projectId) === '1';
}

export function writeAutoExportGranted(projectId: string): void {
  if (projectId) writeStorage(GRANT_KEY_PREFIX + projectId, '1');
}

export function readBatchCap(projectId: string): number {
  if (!projectId) return DEFAULT_AUTO_BATCH_CAP;
  const raw = readStorage(CAP_KEY_PREFIX + projectId);
  if (raw === null) return DEFAULT_AUTO_BATCH_CAP;
  return clampBatchCap(Number(raw));
}

/** 持久化前先收敛，返回实际生效的整数上限供界面回显。 */
export function writeBatchCap(projectId: string, cap: number): number {
  const clamped = clampBatchCap(cap);
  if (projectId) writeStorage(CAP_KEY_PREFIX + projectId, String(clamped));
  return clamped;
}
