/** 模式卡管理的纯逻辑（0.2.9 A 批）：草稿行、排序移动、保存前的差量计算——不发 RPC。 */
import type { ModeCardMeta, ModesMetaUpdateParams, PromoTask } from '@dramaclip/protocol';

/** 管理弹窗里的一行草稿：label/desc 可空改，hidden 开关，order 由行序决定，params 内置预设绑定的出片参数。 */
export interface ModeDraftRow {
  readonly mode: string;
  readonly label: string;
  readonly desc: string;
  readonly hidden: boolean;
  /** 服务端该卡是否已有覆盖（「已改」徽章依据，草稿不改它）。 */
  readonly overridden: boolean;
  /** 内置预设当前绑定的出片参数（与自定义模板对称，可编辑、可随恢复默认清空）。 */
  readonly params: Readonly<Record<string, string>>;
  /** 内置预设的交付形态默认（与自定义模板对称）。 */
  readonly promo_tasks: readonly PromoTask[];
}

/** 两份参数包是否等价（差量只在真变了才发；空值不计）。 */
export function sameParams(a: Readonly<Record<string, string>>, b: Readonly<Record<string, string>>): boolean {
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  return ka.length === kb.length && ka.every((key) => a[key] === b[key]);
}

function sameTasks(a: readonly PromoTask[], b: readonly PromoTask[]): boolean {
  return a.length === b.length && a.every((task, i) => task === b[i]);
}

/** 服务端合并视图 → 可编辑草稿（保持服务端给的展示序）。 */
export function draftRows(cards: readonly ModeCardMeta[]): ModeDraftRow[] {
  return cards.map((card) => ({
    mode: card.mode,
    label: card.label,
    desc: card.desc,
    hidden: card.hidden,
    overridden: card.overridden,
    params: { ...card.params },
    promo_tasks: [...card.promo_tasks],
  }));
}

/** 行上移/下移（delta −1/+1）；越界原样返回——排序是展示属性，不出界的点击不该有副作用。 */
export function moveRow(
  rows: readonly ModeDraftRow[],
  mode: string,
  delta: number,
): ModeDraftRow[] {
  const index = rows.findIndex((row) => row.mode === mode);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= rows.length) return [...rows];
  const next = [...rows];
  const [moved] = next.splice(index, 1);
  if (moved === undefined) return [...rows];
  next.splice(target, 0, moved);
  return next;
}

type Mutable<T> = { -readonly [K in keyof T]: T[K] };

/** 保存前的差量：只把真正改了的字段发给服务端（服务端还会削平与默认同值的字段）。 */
export function changedPatches(
  serverCards: readonly ModeCardMeta[],
  rows: readonly ModeDraftRow[],
): ModesMetaUpdateParams[] {
  const byMode = new Map(serverCards.map((card) => [card.mode, card]));
  const patches: ModesMetaUpdateParams[] = [];
  rows.forEach((row, position) => {
    const server = byMode.get(row.mode);
    if (server === undefined) return;
    const serverPosition = serverCards.findIndex((card) => card.mode === row.mode);
    const patch: Mutable<ModesMetaUpdateParams> = { mode: row.mode };
    if (row.label !== server.label) patch.label = row.label;
    if (row.desc !== server.desc) patch.desc = row.desc;
    if (row.hidden !== server.hidden) patch.hidden = row.hidden;
    // 比「服务端清单里的位置」而不是 order 数值：手动写稀疏 order（如 9）合法，
    // 但打开弹窗不等于用户改过排序。
    if (position !== serverPosition) patch.order = position;
    // 内置预设的出片参数：整包替换语义（服务端按传入覆盖 params 键）；只在真变了才发。
    if (!sameParams(row.params, server.params)) patch.params = { ...row.params };
    if (!sameTasks(row.promo_tasks, server.promo_tasks)) patch.promo_tasks = [...row.promo_tasks];
    if (
      patch.label !== undefined ||
      patch.desc !== undefined ||
      patch.hidden !== undefined ||
      patch.order !== undefined ||
      patch.params !== undefined ||
      patch.promo_tasks !== undefined
    ) {
      patches.push(patch);
    }
  });
  return patches;
}

/** 保存钮的可点判据：每行都得有名字（卡片没名字=网格里出现一张空白卡）。 */
export function allLabelsValid(rows: readonly ModeDraftRow[]): boolean {
  return rows.every((row) => row.label.trim() !== '');
}
