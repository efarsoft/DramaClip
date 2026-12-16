#!/usr/bin/env node
/**
 * 证明两版之间 TS/JS 文件的改动只碰了注释：去掉注释重新打印后逐字节一致。
 * 用法：
 *   node scripts/verify_comment_only.mjs --from <提交> [--to <提交>]   不给 --to 即对比工作区
 * Python 侧的同类证明：python -m tools.comment_audit prove --from <提交>
 * 未跟踪代码文件按结构改动处理，不能混进纯注释提交。
 */
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

const require = createRequire(import.meta.url);
const ts = require('typescript');
const EXTENSIONS = new Set(['.ts', '.tsx', '.mts', '.js', '.jsx', '.mjs', '.cjs']);

const args = process.argv.slice(2);
const fromIndex = args.indexOf('--from');
if (fromIndex === -1 || !args[fromIndex + 1]) {
  console.error('用法：node scripts/verify_comment_only.mjs --from <提交> [--to <提交>]');
  process.exit(2);
}
const fromRev = args[fromIndex + 1];
const toIndex = args.indexOf('--to');
const toRev = toIndex === -1 ? undefined : args[toIndex + 1];

// 以当前目录所在的仓库为准，别的检出目录里也能用。
const git = (...rest) =>
  execFileSync('git', rest, { cwd: process.cwd(), encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
const repo = git('rev-parse', '--show-toplevel').trim();
const show = (rev, file) => git('show', `${rev}:${file}`);

function scriptKind(file) {
  if (file.endsWith('.tsx')) return ts.ScriptKind.TSX;
  if (/\.(js|jsx|mjs|cjs)$/.test(file)) return ts.ScriptKind.JSX;
  return ts.ScriptKind.TS;
}

/** 去掉注释后重新打印：格式归一，只剩下代码本身。 */
function codeShape(source, file) {
  const parsed = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, false, scriptKind(file));
  const printer = ts.createPrinter({ removeComments: true, newLine: ts.NewLineKind.LineFeed });
  return printer.printFile(parsed);
}

const modified = [];
const structural = [];
for (const row of git('diff', '--name-status', fromRev, ...(toRev ? [toRev] : [])).split('\n')) {
  if (!row) continue;
  const fields = row.split('\t');
  const file = fields[fields.length - 1];
  if (EXTENSIONS.has(path.extname(file))) (fields[0] === 'M' ? modified : structural).push(file);
}
if (!toRev) {
  for (const file of git('ls-files', '--others', '--exclude-standard').split('\n')) {
    if (file && EXTENSIONS.has(path.extname(file))) structural.push(file);
  }
}

const failed = [];
for (const file of modified) {
  const before = show(fromRev, file);
  const after = toRev ? show(toRev, file) : readFileSync(path.join(repo, file), 'utf8');
  if (codeShape(before, file) !== codeShape(after, file)) failed.push(file);
}

const okCount = modified.length - failed.length;
console.log(`改动过的 TS/JS ${modified.length} 个：${okCount} 个只动了注释，${failed.length} 个动了代码；新增/删除/改名 ${structural.length} 个`);
for (const file of [...structural, ...failed]) console.log(`  [不是纯注释改动] ${file}`);
process.exitCode = failed.length || structural.length ? 1 : 0;
