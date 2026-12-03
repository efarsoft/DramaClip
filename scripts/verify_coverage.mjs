#!/usr/bin/env node
/**
 * 服务端覆盖率趋势（P5-1）：跑全量 service 测试并落 JSON/HTML 报告。
 *
 * 与 `test:core` 的分界线：覆盖率**不进门禁**。它回答的是「这一轮改动让哪些模块
 * 从有人测变成没人测」，而不是「低于某个数就红」——本地优先项目里大量平台分支
 * （Windows CUDA / 云端 / 本地运行环境）本来就不可能在同一台机器上全绿，硬性
 * fail-under 只会逼人写凑数断言。
 *
 * 用法：
 *   npm run test:coverage
 *   npm run test:coverage -- tests/api/test_analysis.py
 */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const serviceDir = path.join(root, 'service');
const python = process.platform === 'win32'
  ? path.join(serviceDir, '.venv', 'Scripts', 'python.exe')
  : path.join(serviceDir, '.venv', 'bin', 'python');

if (!fs.existsSync(python)) {
  console.error(`[coverage] 找不到虚拟环境 Python：${python}`);
  process.exit(2);
}

const outDir = path.join(root, 'coverage');
fs.mkdirSync(outDir, { recursive: true });

const extra = process.argv.slice(2);
const args = [
  '-m', 'pytest',
  ...(extra.length > 0 ? extra : ['tests']),
  '--cov',
  '--cov-report=term-missing:skip-covered',
  `--cov-report=json:${path.join(outDir, 'coverage.json')}`,
  `--cov-report=html:${path.join(outDir, 'html')}`,
];

console.log(`[coverage] ${python} ${args.join(' ')}（cwd=${serviceDir}）`);
const result = spawnSync(python, args, {
  cwd: serviceDir,
  stdio: 'inherit',
  env: {
    ...process.env,
    PYTHONIOENCODING: 'utf-8',
    // 覆盖率插桩会放大首次冷导入（jieba/模型）的耗时；任务等待阈值只在这个
    // 诊断跑里放宽，普通 `test:core` 仍按 30s 判超时，不改产品门禁。
    DRAMACLIP_TEST_JOB_TIMEOUT: '90',
  },
});

if (result.error) {
  console.error(`[coverage] 启动失败：${result.error.message}`);
  process.exit(2);
}
if (result.status !== 0) {
  console.error(`[coverage] 测试未通过（exit=${result.status}）——覆盖率报告仍保留在 ${outDir}`);
}
process.exit(result.status ?? 2);
