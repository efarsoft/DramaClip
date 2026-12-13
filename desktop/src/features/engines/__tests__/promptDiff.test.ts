// @vitest-environment node
/** 行级 diff：LCS 的四种基本形态、行号归属、折叠与增删计数。 */
import { describe, expect, it } from 'vitest';
import { diffLines, diffStats, foldDiff } from '../promptDiff';

function kinds(base: string, current: string): string {
  return diffLines(base, current)
    .map((line) => `${line.kind}:${line.text}`)
    .join('|');
}

describe('diffLines 四种基本形态', () => {
  it('纯追加：原封不动在前，新增行在后', () => {
    expect(kinds('A\nB', 'A\nB\nC')).toBe('same:A|same:B|add:C');
  });

  it('纯删除：被删行记删除，其余共用', () => {
    expect(kinds('A\nB\nC', 'A\nC')).toBe('same:A|del:B|same:C');
  });

  it('中间改一行：旧行记删、新行记增，不把整段判成变化', () => {
    expect(kinds('A\nB\nC', 'A\nX\nC')).toBe('same:A|del:B|add:X|same:C');
  });

  it('首行改：第一行就是变化块，后面仍是共用行', () => {
    expect(kinds('A\nB', 'X\nB')).toBe('del:A|add:X|same:B');
  });
});

describe('diffLines 边界', () => {
  it('两边都空：没有行可画，也不编出一行空串', () => {
    expect(diffLines('', '')).toEqual([]);
  });

  it('完全相同：全 same，且一条 add/del 都没有', () => {
    const lines = diffLines('A\nB\nC', 'A\nB\nC');
    expect(lines.map((line) => line.kind)).toEqual(['same', 'same', 'same']);
    expect(diffStats(lines)).toEqual({ added: 0, removed: 0 });
  });

  it('从空到有：整体是新增，行号从 1 起', () => {
    const lines = diffLines('', 'A\nB');
    expect(lines.map((line) => `${line.kind}:${String(line.no)}`)).toEqual(['add:1', 'add:2']);
  });

  it('行号各归各稿：add 用新稿行号，del 用旧稿行号', () => {
    const lines = diffLines('A\nB\nC', 'A\nC');
    const removed = lines.find((line) => line.kind === 'del');
    const last = lines.at(-1);
    expect(removed?.no).toBe(2);
    expect(last?.kind).toBe('same');
    expect(last?.no).toBe(2);
  });
});

describe('foldDiff 折叠', () => {
  it('50 行只改 1 行：只留变化块与上下各 2 行，其余折成两条占位', () => {
    const base = Array.from({ length: 50 }, (_v, index) => `line ${String(index + 1)}`);
    const current = [...base];
    current[25] = 'changed';
    const rows = foldDiff(diffLines(base.join('\n'), current.join('\n')));
    const same = rows.filter((row) => row.kind === 'line' && row.line.kind === 'same');
    const gaps = rows.filter((row): row is { kind: 'gap'; count: number } => row.kind === 'gap');
    expect(same.length).toBeLessThanOrEqual(6);
    expect(gaps.map((row) => row.count)).toEqual([23, 22]);
  });

  it('全文都改了：不留占位，行数等于 diff 行数', () => {
    const rows = foldDiff(diffLines('A', 'B'));
    expect(rows.every((row) => row.kind === 'line')).toBe(true);
    expect(rows).toHaveLength(2);
  });

  it('没有任何变化：折叠后仍保留全部行，不谎报「忽略 N 行」', () => {
    const rows = foldDiff(diffLines('A\nB', 'A\nB'));
    expect(rows).toHaveLength(2);
    expect(rows.some((row) => row.kind === 'gap')).toBe(false);
  });
});

describe('diffStats', () => {
  it('替换一行记为一增一删：界面上的 +A −D 与「改了 N 行」同一份口径', () => {
    expect(diffStats(diffLines('A\nB\nC', 'A\nX\nC'))).toEqual({ added: 1, removed: 1 });
  });
});
