#!/usr/bin/env node
/**
 * 把 skills/ 下的 Agent Skill 以 Windows junction 形式落位，供各宿主发现：
 *   .agents/skills/<name>   → skills/<name>
 *   .claude/skills/<name>   → 同上
 *
 * 安全纪律：
 * - 只创建/修复符号链接或 junction；遇到同名真实目录/文件一律拒绝，绝不递归删除；
 * - 检测并清理陈旧落位，但只清理链接，不碰真实目录；
 * - 源目录 skills/ 是唯一真相源，新克隆机器跑一次本脚本即可重建。
 *
 * 用法：
 *   node scripts/setup_agent_skills.mjs
 *   node scripts/setup_agent_skills.mjs --check
 */
import {
  existsSync,
  lstatSync,
  mkdirSync,
  readdirSync,
  realpathSync,
  rmdirSync,
  symlinkSync,
  unlinkSync,
} from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE_DIR = path.join(ROOT, 'skills');
const TARGET_ROOTS = [path.join(ROOT, '.agents', 'skills'), path.join(ROOT, '.claude', 'skills')];

function listSkills() {
  return readdirSync(SOURCE_DIR, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .filter((entry) => existsSync(path.join(SOURCE_DIR, entry.name, 'SKILL.md')))
    .map((entry) => entry.name)
    .sort();
}

function lstatOrNull(entryPath) {
  try {
    return lstatSync(entryPath);
  } catch {
    return null;
  }
}

function isLink(entryPath) {
  return lstatOrNull(entryPath)?.isSymbolicLink() === true;
}

function linkMatches(link, target) {
  try {
    return realpathSync(link) === realpathSync(target);
  } catch {
    return false;
  }
}

/** 只删除链接本身；junction 在 Windows 上也是 reparse point，不能用 recursive rm。 */
function removeLink(link) {
  try {
    unlinkSync(link);
  } catch (error) {
    // 少数 Windows 版本对目录 junction 需要 rmdir；仍然只删链接节点，不递归。
    if (error?.code === 'EPERM' || error?.code === 'EISDIR') {
      try {
        rmdirSync(link);
        return;
      } catch {
        // 下面抛原错误，调用方会明确失败。
      }
    }
    throw error;
  }
}

function ensureLink(link, target, { check }) {
  const stat = lstatOrNull(link);
  if (stat !== null) {
    if (!stat.isSymbolicLink()) {
      return { state: check ? 'blocked' : 'error', reason: '同名真实目录/文件，拒绝替换' };
    }
    if (linkMatches(link, target)) return { state: 'ok' };
    if (check) return { state: 'mismatch', reason: '链接目标不一致' };
    removeLink(link);
  } else if (check) {
    return { state: 'missing' };
  }

  mkdirSync(path.dirname(link), { recursive: true });
  symlinkSync(target, link, 'junction');
  return { state: stat === null ? 'created' : 'repaired' };
}

function staleLinks(targetRoot, skills) {
  if (!existsSync(targetRoot)) return [];
  const known = new Set(skills);
  return readdirSync(targetRoot)
    .filter((name) => !known.has(name))
    .map((name) => path.join(targetRoot, name))
    .filter((entryPath) => isLink(entryPath));
}

function main() {
  const check = process.argv.includes('--check');
  const skills = listSkills();
  if (skills.length === 0) {
    console.error('skills/ 下没有带 SKILL.md 的目录，无事可做');
    process.exit(1);
  }

  const report = [];
  let mismatch = false;
  let blocked = false;
  for (const targetRoot of TARGET_ROOTS) {
    if (!check) mkdirSync(targetRoot, { recursive: true });

    for (const stale of staleLinks(targetRoot, skills)) {
      mismatch = true;
      if (check) {
        report.push(`${path.relative(ROOT, stale)} : stale（--check 不删除）`);
      } else {
        removeLink(stale);
        report.push(`${path.relative(ROOT, stale)} : removed-stale-link`);
      }
    }

    for (const name of skills) {
      const target = path.join(SOURCE_DIR, name);
      const link = path.join(targetRoot, name);
      const result = ensureLink(link, target, { check });
      if (['blocked', 'error', 'missing', 'mismatch'].includes(result.state)) mismatch = true;
      if (['blocked', 'error'].includes(result.state)) blocked = true;
      report.push(
        `${path.relative(ROOT, link)} → ${path.relative(ROOT, target)} : ${result.state}`
        + (result.reason ? `（${result.reason}）` : ''),
      );
    }
  }

  for (const line of report) console.log(line);
  if (blocked) {
    console.error('存在同名真实目录/文件，已拒绝替换；请人工确认后移走再运行。');
    process.exit(1);
  }
  if (check) {
    console.log(mismatch ? 'check: 存在缺失、不一致或陈旧落位' : 'check: 全部落位一致');
    process.exit(mismatch ? 1 : 0);
  }
  console.log('落位完成；重复运行幂等。真机验证：Claude Code / Codex 中应能发现上述 skill。');
}

main();
