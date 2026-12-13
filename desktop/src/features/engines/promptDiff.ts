/** 提示词行级 diff：纯函数，不引第三方库。
 *
 * 为什么是行级：提示词是长句自然语言，用户要判断的是「加了一段 / 改掉哪句」；
 * 字符级 diff 只会把整段刷成碎红绿，看不出改了哪句。
 * 为什么自己写：只需 LCS 与折叠两件事，引一个 diff 库反而是给渲染层多一层黑盒。
 */

export type DiffKind = 'same' | 'add' | 'del';

export interface DiffLine {
  readonly kind: DiffKind;
  readonly text: string;
  /** 行号：add / same 用新稿行号，del 用旧稿行号；空串也给号，行序不重排。 */
  readonly no: number | null;
}

export interface DiffStats {
  readonly added: number;
  readonly removed: number;
}

/** 折叠后的一行：变化行本身，或「这里省了 N 行」的占位。 */
export type FoldRow =
  | { readonly kind: 'line'; readonly line: DiffLine }
  | { readonly kind: 'gap'; readonly count: number };

/** DP 表上限：单条提示词最多 2 万字、行数百级；真超了就直接整段替换，不把界面卡死。 */
const MAX_CELLS = 1_000_000;

/** 默认变化块上下各留几行上下文。 */
const DEFAULT_CONTEXT = 2;

function splitLines(text: string): string[] {
  return text === '' ? [] : text.split('\n');
}

function lineAt(lines: readonly string[], index: number): string {
  return lines[index] ?? '';
}

/** 整段替换的降级结果：不做 LCS，但差异仍然看得见。 */
function replacedWholesale(left: readonly string[], right: readonly string[]): DiffLine[] {
  return [
    ...left.map((text, index): DiffLine => ({ kind: 'del', text, no: index + 1 })),
    ...right.map((text, index): DiffLine => ({ kind: 'add', text, no: index + 1 })),
  ];
}

/** 逐行比对。`base` 是默认值，`current` 是当前生效值。 */
export function diffLines(base: string, current: string): DiffLine[] {
  const left = splitLines(base);
  const right = splitLines(current);
  if (left.length * right.length > MAX_CELLS) return replacedWholesale(left, right);

  // 后缀 LCS 长度表：table[i][j] = left[i:] 与 right[j:] 的最长公共子序列长度
  const cols = right.length + 1;
  const table = new Uint32Array((left.length + 1) * cols);
  for (let i = left.length - 1; i >= 0; i -= 1) {
    for (let j = right.length - 1; j >= 0; j -= 1) {
      const below = table[(i + 1) * cols + j] ?? 0;
      const rightward = table[i * cols + j + 1] ?? 0;
      table[i * cols + j] =
        lineAt(left, i) === lineAt(right, j) ? (table[(i + 1) * cols + j + 1] ?? 0) + 1 : Math.max(below, rightward);
    }
  }

  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < left.length && j < right.length) {
    if (lineAt(left, i) === lineAt(right, j)) {
      out.push({ kind: 'same', text: lineAt(left, i), no: j + 1 });
      i += 1;
      j += 1;
    } else if ((table[(i + 1) * cols + j] ?? 0) >= (table[i * cols + j + 1] ?? 0)) {
      out.push({ kind: 'del', text: lineAt(left, i), no: i + 1 });
      i += 1;
    } else {
      out.push({ kind: 'add', text: lineAt(right, j), no: j + 1 });
      j += 1;
    }
  }
  while (i < left.length) {
    out.push({ kind: 'del', text: lineAt(left, i), no: i + 1 });
    i += 1;
  }
  while (j < right.length) {
    out.push({ kind: 'add', text: lineAt(right, j), no: j + 1 });
    j += 1;
  }
  return out;
}

/** 只留变化块与上下各 `context` 行，其余折成「忽略 N 行」。 */
export function foldDiff(lines: readonly DiffLine[], context: number = DEFAULT_CONTEXT): FoldRow[] {
  // 一条变化都没有：全给出去，别把整段折成「忽略 50 行」还什么变化都不给看
  if (!lines.some((line) => line.kind !== 'same')) return lines.map((line) => ({ kind: 'line', line }));
  const keep = lines.map(() => false);
  lines.forEach((line, index) => {
    if (line.kind === 'same') return;
    const from = Math.max(0, index - context);
    const to = Math.min(lines.length - 1, index + context);
    for (let k = from; k <= to; k += 1) keep[k] = true;
  });

  const rows: FoldRow[] = [];
  let gap = 0;
  lines.forEach((line, index) => {
    if (keep[index] === true) {
      if (gap > 0) {
        rows.push({ kind: 'gap', count: gap });
        gap = 0;
      }
      rows.push({ kind: 'line', line });
      return;
    }
    gap += 1;
  });
  if (gap > 0) rows.push({ kind: 'gap', count: gap });
  return rows;
}

/** 增删行数统计：界面文案「改了 N 行」与「+A −D」同一份口径。 */
export function diffStats(lines: readonly DiffLine[]): DiffStats {
  let added = 0;
  let removed = 0;
  for (const line of lines) {
    if (line.kind === 'add') added += 1;
    if (line.kind === 'del') removed += 1;
  }
  return { added, removed };
}
