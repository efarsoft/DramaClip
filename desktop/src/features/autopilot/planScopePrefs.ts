/**
 * 自动链首次授权时的规划规模偏好（按项目记住）。
 *
 * 与每批导出上限同为渲染层本机偏好：这里只决定建链快照里的模式与每模式方案数，
 * 服务端仍会校验模式是否在菜单内、钳制 K 与预算。存储是 JSON，脏值/已隐藏或退役
 * 模式在读取时剔除并回退默认，避免把失效 id 送进规划导致整批等待。
 */

const PLAN_KEY_PREFIX = 'dramaclip.autopilot.plan.';

/** 首次自动规划的保守起步：一个主力解说模式、每模式一条候选；规模可在授权弹窗调。 */
export const DEFAULT_PLAN_K = 1;
/** 与服务端 narration.plan_variants 的 _MAX_VARIANTS 对齐。 */
export const MAX_PLAN_K = 8;
const MIN_PLAN_K = 1;

/** 无历史批次且用户未改选时的首选模式；被隐藏/退役后按可用菜单顺序回退。 */
const PREFERRED_DEFAULT_MODE = 'dialogue_narration';

export interface PlanScope {
  modes: string[];
  k: number;
}

export function clampPlanK(raw: unknown): number {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return DEFAULT_PLAN_K;
  const floored = Math.floor(raw);
  if (floored < MIN_PLAN_K) return MIN_PLAN_K;
  if (floored > MAX_PLAN_K) return MAX_PLAN_K;
  return floored;
}

/** 默认勾选：优先剧情解说，否则取可用菜单第一个；菜单为空时返回空数组（由 UI 阻止提交）。 */
export function defaultPlanModes(availableModes: readonly string[]): string[] {
  if (availableModes.includes(PREFERRED_DEFAULT_MODE)) return [PREFERRED_DEFAULT_MODE];
  const first = availableModes.find((mode) => typeof mode === 'string' && mode !== '');
  return first === undefined ? [] : [first];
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
    // 配额或隐私模式：本次会话 state 仍生效。
  }
}

function normalizeModes(raw: unknown, availableModes: readonly string[]): string[] | null {
  if (!Array.isArray(raw)) return null;
  const allowed = availableModes.length > 0 ? new Set(availableModes) : null;
  const modes: string[] = [];
  for (const item of raw) {
    if (typeof item !== 'string' || item.trim() === '') continue;
    const mode = item.trim();
    if (allowed !== null && !allowed.has(mode)) continue;
    if (!modes.includes(mode)) modes.push(mode);
  }
  return modes;
}

/** 读取并收敛某项目的规划规模；无记录或整组失效时回退到当前默认。 */
export function readPlanScope(
  projectId: string,
  availableModes: readonly string[],
): PlanScope {
  const fallback: PlanScope = {
    modes: defaultPlanModes(availableModes),
    k: DEFAULT_PLAN_K,
  };
  if (!projectId) return fallback;
  const raw = readStorage(PLAN_KEY_PREFIX + projectId);
  if (raw === null) return fallback;
  try {
    const parsed = JSON.parse(raw) as { modes?: unknown; k?: unknown };
    const storedModes = normalizeModes(parsed.modes, availableModes);
    const modes =
      storedModes !== null && storedModes.length > 0
        ? storedModes
        : fallback.modes;
    return { modes, k: clampPlanK(parsed.k) };
  } catch {
    return fallback;
  }
}

/** 收敛后写回并返回实际生效值。 */
export function writePlanScope(projectId: string, scope: PlanScope): PlanScope {
  const normalized: PlanScope = {
    modes: Array.isArray(scope.modes)
      ? [...new Set(scope.modes.filter((m) => typeof m === 'string' && m !== ''))]
      : [],
    k: clampPlanK(scope.k),
  };
  if (projectId) writeStorage(PLAN_KEY_PREFIX + projectId, JSON.stringify(normalized));
  return normalized;
}
