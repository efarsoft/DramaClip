// @vitest-environment node
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';
import ts from 'typescript';

/**
 * 注释棘轮（docs/04「注释规约」）：注释里的历史标记只许降不许升，新文件必须为零。
 * 分类规则与服务端 tools/comment_audit.py 共用同一份样本做对拍，改一边要同步改另一边。
 * 清理后在 desktop/ 下用 `UPDATE_COMMENT_LEDGER=1 npx vitest run src/__tests__/commentHygiene.test.ts` 重写台账；
 * 设 COMMENT_WORKLIST=<路径片段|all> 时打印工单（行号、类别、原文）。
 */

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '..', '..', '..');
const LEDGER = path.join(HERE, 'commentHygiene.ratchet.json');
const SCAN_ROOTS = ['desktop/src', 'desktop/main', 'protocol/ts', 'scripts'];
const EXTENSIONS = new Set(['.ts', '.tsx', '.mts', '.js', '.jsx', '.mjs', '.cjs']);
const SKIP_DIRS = new Set(['node_modules', 'dist', 'release', '__snapshots__']);

const HARD: [string, RegExp][] = [
  [
    'DATE',
    /20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|20\d{2}\s*年\s*\d{1,2}\s*月|\d{1,2}\s*月\s*\d{1,2}\s*日/,
  ],
  [
    'HASH',
    /(?<![0-9A-Za-z])(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7,10}(?![0-9A-Za-z])/,
  ],
  [
    'LABEL',
    /(?<![A-Za-z0-9_])[WM]\d{1,2}(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])[A-S]\s?线|批\s?[A-Z](?![A-Za-z])|批\s?[一二三四五六七八九十]|批\s?\d(?!\d)|A-M\d|(?<![A-Za-z0-9_])P\d[a-c](?![A-Za-z0-9_])/,
  ],
  ['JARGON', /业主|并行会话|另一个会话|外部会话|本会话|这次会话|会话里|另一会话/],
  ['VERSION', /(?<![0-9A-Za-z.])v?0\.[2-9]\.\d+(?![0-9A-Za-z.])/],
];
const NARRATIVE =
  /原来|此前|当初|早先|曾|以前是|之前是|改成|改为|已改|已删|已拆|已迁|已挪|已并入|已下沉|已升级|修复了|修复前|修复后|旧口径|老口径|历史遗留|老逻辑|旧逻辑|新增于|不再是/;
const SHORTDATE = /(?<![0-9A-Za-z.])(1[0-2]|0?[1-9])-(0?[1-9]|[12][0-9]|3[01])(?![0-9A-Za-z.])/;
const SHORTDATE_CONTEXT = /起|实锤|实测|审查|裁决|装测|对拍|事故|上线|修复|补位/;
// 工具指令不是注释内容（eslint-disable / @ts-expect-error 等），整块不计。
const PRAGMA =
  /^\s*(eslint-disable|eslint-enable|@ts-|ts-expect-error|ts-ignore|prettier-ignore|@vitest-environment|@__PURE__|c8 |istanbul )/;

interface Sample {
  text: string;
  cls: string | null;
}

function classify(text: string): string | null {
  for (const [name, pattern] of HARD) {
    if (pattern.test(text)) return name;
  }
  if (NARRATIVE.test(text)) return 'NARRATIVE';
  if (SHORTDATE.test(text) && SHORTDATE_CONTEXT.test(text)) return 'SHORTDATE';
  return null;
}

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (!SKIP_DIRS.has(entry.name)) walk(path.join(dir, entry.name), out);
    } else if (EXTENSIONS.has(path.extname(entry.name))) {
      out.push(path.join(dir, entry.name));
    }
  }
  return out;
}

function scriptKind(file: string): ts.ScriptKind {
  if (file.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (/\.(js|jsx|mjs|cjs)$/.test(file)) return ts.ScriptKind.JSX;
  return ts.ScriptKind.TS;
}

interface CommentLine {
  line: number;
  text: string;
}

/** 取一个文件的全部注释行；JSX 文本、正则、字符串与模板文本不算注释。 */
function commentLines(file: string): CommentLine[] {
  const text = readFileSync(file, 'utf8');
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, scriptKind(file));
  const ranges = new Map<string, ts.CommentRange>();
  const opaqueSpans: [number, number][] = [];
  const opaqueKinds = new Set<ts.SyntaxKind>([
    ts.SyntaxKind.JsxText,
    ts.SyntaxKind.RegularExpressionLiteral,
    ts.SyntaxKind.StringLiteral,
    ts.SyntaxKind.NoSubstitutionTemplateLiteral,
    ts.SyntaxKind.TemplateHead,
    ts.SyntaxKind.TemplateMiddle,
    ts.SyntaxKind.TemplateTail,
  ]);

  const visit = (node: ts.Node): void => {
    if (node.kind === ts.SyntaxKind.JSDoc) return;
    const children = node.getChildren(source);
    if (children.length === 0) {
      if (opaqueKinds.has(node.kind)) opaqueSpans.push([node.getStart(source), node.end]);
      for (const range of ts.getLeadingCommentRanges(text, node.getFullStart()) ?? []) {
        ranges.set(`${String(range.pos)}:${String(range.end)}`, range);
      }
      for (const range of ts.getTrailingCommentRanges(text, node.end) ?? []) {
        ranges.set(`${String(range.pos)}:${String(range.end)}`, range);
      }
      return;
    }
    children.forEach(visit);
  };
  visit(source);

  const out: CommentLine[] = [];
  const comments = [...ranges.values()]
    .filter((range) => !opaqueSpans.some(([start, end]) => range.pos < end && range.end > start))
    .sort((a, b) => a.pos - b.pos);
  for (const range of comments) {
    const comment = text.slice(range.pos, range.end);
    const baseLine = text.slice(0, range.pos).split('\n').length;
    let skipBlock = false;
    comment.split('\n').forEach((raw, index) => {
      const line = raw
        .replace(/^(\/\/|\/\*)/, '')
        .replace(/\*\/$/, '')
        .replace(/^[*/\s]+|[*/\s]+$/g, '');
      if (!line) return;
      if (index === 0 && PRAGMA.test(line)) skipBlock = true;
      if (!skipBlock) out.push({ line: baseLine + index, text: line });
    });
  }
  return out;
}

function commentLinesFor(text: string, extension: string): string[] {
  const dir = mkdtempSync(path.join(tmpdir(), 'dramaclip-comments-'));
  try {
    const file = path.join(dir, `sample${extension}`);
    writeFileSync(file, text);
    return commentLines(file).map(({ text: line }) => line);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function hardHits(file: string): number {
  return commentLines(file).filter(({ text }) => HARD.some(([, pattern]) => pattern.test(text))).length;
}

function scores(): Record<string, number> {
  const files = SCAN_ROOTS.flatMap((root) => walk(path.join(REPO, root)));
  // 自证覆盖：扫描根或扩展名写错，这里会抓到接近 0 个文件而不是静默通过。
  expect(files.length).toBeGreaterThan(300);
  const entries = files
    .map((file) => [path.relative(REPO, file).split(path.sep).join('/'), hardHits(file)] as const)
    .filter(([, hits]) => hits > 0)
    .sort(([a], [b]) => (a < b ? -1 : 1));
  return Object.fromEntries(entries);
}

it('分类器与服务端样本一致', () => {
  const samples = JSON.parse(
    readFileSync(path.join(REPO, 'service', 'tests', 'fixtures', 'comments', 'samples.json'), 'utf8'),
  ) as Sample[];
  const wrong = samples
    .filter((sample) => classify(sample.text) !== sample.cls)
    .map(
      (sample) =>
        `${JSON.stringify(sample.text)} 期望 ${String(sample.cls)}，实得 ${String(classify(sample.text))}`,
    );
  expect(wrong).toEqual([]);
});

it('注释提取不把 JSX 文本、正则、字符串或模板文本当注释', () => {
  const cases: [string, string, string[]][] = [
    ['tsx', 'const x = <div>// 2026-12-16</div>;', []],
    ['tsx', 'const x = <div>/* 2026-12-16 */</div>;', []],
    ['ts', String.raw`const r = /https?:\/\//;`, []],
    ['ts', 'const x = "// 2026-12-16";', []],
    ['ts', 'const x = `// 2026-12-16`;', []],
    ['ts', 'const x = `hello ${foo({a: 1})} // 2026-12-16`;', []],
    ['ts', '// 2026-12-16\nconst x = 1;', ['2026-12-16']],
    ['ts', '/* 2026-12-16 */\nconst x = 1;', ['2026-12-16']],
    ['ts', 'const x = 1; // 2026-12-16', ['2026-12-16']],
    ['tsx', 'const x = <div>{/* 2026-12-16 */}</div>;', ['2026-12-16']],
    ['ts', 'const x = `hello ${foo /* 2026-12-16 */ + 1}`;', ['2026-12-16']],
    ['ts', '/** 2026-12-16 */\nfunction f() {}', ['2026-12-16']],
    ['ts', '// eslint-disable-next-line no-console\nconsole.log(1);', []],
  ];
  for (const [extension, source, expected] of cases) {
    expect(commentLinesFor(source, `.${extension}`), source).toEqual(expected);
  }
});

it('注释里的历史标记只降不升，新文件为零', () => {
  const current = scores();
  if (process.env.UPDATE_COMMENT_LEDGER) {
    const ledger = { _doc: '注释棘轮台账：仓库根相对路径 → 注释里的历史标记行数。只许降不许升。', files: current };
    writeFileSync(LEDGER, `${JSON.stringify(ledger, null, 1)}\n`);
    return;
  }
  const ledger = JSON.parse(readFileSync(LEDGER, 'utf8')) as { files: Record<string, number> };
  const problems: string[] = [];
  for (const [file, count] of Object.entries(current)) {
    const budget = ledger.files[file];
    if (budget === undefined) problems.push(`新出现 ${String(count)} 行历史标记：${file}`);
    else if (count > budget) {
      problems.push(`${file}：${String(count)} 行，台账 ${String(budget)} 行（只许降不许升）`);
    }
    else if (count < budget) {
      problems.push(`${file}：已降到 ${String(count)} 行，请把台账从 ${String(budget)} 下调`);
    }
  }
  const stale = Object.keys(ledger.files).filter((file) => !(file in current));
  expect(stale, '台账键已还清账（请删掉死键）').toEqual([]);
  expect(problems).toEqual([]);
});

it('工单：COMMENT_WORKLIST=<路径片段|all> 时列出硬标记与待人工判断的行', () => {
  const spec = process.env.COMMENT_WORKLIST;
  if (!spec) return;
  const needles = spec.split('|');
  const wanted = (file: string): boolean =>
    needles.some((needle) => needle === 'all' || file.split(path.sep).join('/').includes(needle));
  for (const file of SCAN_ROOTS.flatMap((root) => walk(path.join(REPO, root))).filter(wanted)) {
    const rel = path.relative(REPO, file).split(path.sep).join('/');
    const rows = commentLines(file)
      .map(({ line, text }) => ({ line, text, cls: classify(text) }))
      .filter((row) => row.cls !== null);
    if (rows.length === 0) continue;
    const body = rows
      .map((row) => `  ${String(row.line).padStart(4)} [${String(row.cls)}] ${row.text.trim().slice(0, 160)}`)
      .join('\n');
    process.stdout.write(`## ${rel}\n${body}\n`);
  }
});
