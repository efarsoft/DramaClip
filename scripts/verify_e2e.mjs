#!/usr/bin/env node
/**
 * 持久化 e2e 冒烟脚本（回归工具）：起独立服务实例，验证
 * 心跳握手 → 模型清单 → 预筛 → 编排 → 导出 全链路。
 * 用法：node scripts/verify_e2e.mjs [--modes a,b,c]
 *
 * ⚠️ 读写真实 <repo>/data/（增量回归依赖已分析项目缓存），不是隔离快照——
 * 需要隔离的验证走 scripts/verify_modes.py 或 seed_scale_data.py。
 * 退出码即门禁：导出被拒 / 任务非 completed / 服务错误日志 >0 条 → 1。
 */
import net from 'node:net';
import { spawn, execSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = path.resolve(fileURLToPath(import.meta.url), '..', '..');
const port = 51890;
const token = 'e2e'.padEnd(64, '0');
const dataDirArg = process.argv
  .find((arg) => arg.startsWith('--data-dir='))
  ?.split('=')[1];
const dataDir = dataDirArg === undefined
  ? path.join(repoRoot, 'data')
  : path.resolve(repoRoot, dataDirArg);
const modesArg = process.argv
  .find((arg) => arg.startsWith('--modes='))
  ?.split('=')[1];
const modes = (modesArg ?? 'raw_clip,dialogue_narration').split(',');

let send = null;
let buffer = '';
const pending = new Map();
let nextId = 0;
let failures = 0;

const server = net.createServer((socket) => {
  send = (payload) => socket.write(JSON.stringify(payload) + '\n');
  socket.setEncoding('utf8');
  socket.on('data', (chunk) => {
    buffer += chunk;
    let idx = buffer.indexOf('\n');
    while (idx >= 0) {
      const line = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 1);
      if (line) handleLine(line);
      idx = buffer.indexOf('\n');
    }
  });
  socket.on('error', () => socket.destroy());
});

function handleLine(line) {
  const msg = JSON.parse(line);
  if (msg.type === 'hello') {
    console.log('[e2e] 握手 OK:', msg.service_version);
    send({ type: 'hello-ack', app_version: 'e2e', protocol_version: 1 });
    return;
  }
  if (msg.id !== undefined && pending.has(msg.id)) {
    const entry = pending.get(msg.id);
    pending.delete(msg.id);
    clearTimeout(entry.timer);
    if (msg.error) entry.reject(new Error(`[${msg.error.code}] ${msg.error.message}`));
    else entry.resolve(msg.result);
    return;
  }
  if (msg.method === 'log.append' && msg.params.level === 'error') {
    failures += 1;
    console.log(`[e2e][error] ${msg.params.message}`);
  }
}

function rpc(method, params = {}, timeoutMs = 120000) {
  return new Promise((resolve, reject) => {
    if (send === null) {
      reject(new Error(`服务尚未连上: ${method}`));
      return;
    }
    nextId += 1;
    const id = `e2e-${nextId}`;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`RPC 超时: ${method}`));
    }, timeoutMs);
    pending.set(id, { resolve, reject, timer });
    send({ jsonrpc: '2.0', id, method, params });
  });
}

async function waitJob(jobId, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    let status = null;
    try {
      status = await rpc('analysis.status', { job_id: jobId }, 30000);
    } catch {
      // 查询瞬时忙/超时不等于任务失败：下一轮再取。
    }
    if (status !== null && ['completed', 'failed', 'cancelled'].includes(status.status)) return status;
    if (Date.now() > deadline) throw new Error('任务超时');
    await new Promise((r) => setTimeout(r, 3000));
  }
}

async function main() {
  await new Promise((resolve) => server.listen(port, '127.0.0.1', resolve));
  console.log(`[e2e] 模式: ${modes.join(', ')}`);
  console.log(`[e2e] 数据目录: ${dataDir}${dataDirArg === undefined ? '（真实库，非隔离快照）' : '（隔离快照）'}`);
  const py = spawn(path.join(repoRoot, 'service', '.venv', 'Scripts', 'python.exe'), ['-m', 'dramaclip'], {
    cwd: path.join(repoRoot, 'service'),
    env: {
      ...process.env,
      DRAMACLIP_SERVICE_ADDRESS: `127.0.0.1:${port}`,
      DRAMACLIP_AUTH_TOKEN: token,
      DRAMACLIP_DATA_DIR: dataDir,
      HF_HUB_OFFLINE: '1',
      PYTHONUNBUFFERED: '1',
    },
    stdio: ['ignore', 'inherit', 'inherit'],
  });
  // 握手要等启动完成（迁移/清扫/预热）——固定 3s 在慢机上必然错过；最多等 90s。
  let ping = null;
  for (let attempt = 0; attempt < 180; attempt += 1) {
    try {
      ping = await rpc('system.ping', {}, 2000);
      break;
    } catch {
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  if (ping === null) throw new Error('服务未在 90s 内完成握手');
  console.log('[e2e] ping:', ping.service_version);

  const importDir = process.argv
    .find((arg) => arg.startsWith('--import='))
    ?.split('=')[1];
  if (importDir !== undefined) {
    const name =
      process.argv.find((arg) => arg.startsWith('--name='))?.split('=')[1] ??
      path.basename(importDir);
    const created = await rpc('project.create', { name, source_path: importDir });
    const scanned = await rpc('project.scan_episodes', { project_id: created.id });
    console.log(`[e2e] 已导入项目「${name}」：${scanned.length} 集`);
  }

  const projects = await rpc('project.list');
  const wanted =
    process.argv.find((arg) => arg.startsWith('--project='))?.split('=')[1] ?? '';
  const candidates = projects.filter((p) => p.episode_count > 0);
  const project =
    candidates.find((p) => wanted !== '' && p.name.includes(wanted)) ??
    candidates.sort((a, b) => b.created_at - a.created_at)[0];
  if (project === undefined) {
    console.log('[e2e] 未找到含已完成剧集的项目');
    process.exit(1);
  }
  console.log(`[e2e] 项目: ${project.name}`);

  // 预筛 + 全量分析（跳过已完成集）
  const episodes = (await rpc('project.get', { project_id: project.id })).episodes;
  // 预筛只在长剧时跑（选集才有意义）；阈值关联设置页「全量分析推荐阈值」
  const settingsAll = await rpc('settings.get', {}).catch(() => ({}));
  const fullThreshold = Number(settingsAll['analysis.full_threshold']) || 15;
  console.log(`[e2e] 全量分析推荐阈值: ${fullThreshold} 集`);
  if (episodes.length > fullThreshold) {
    const prescreen = await rpc('analysis.prescreen', { project_id: project.id }).catch(() => null);
    if (prescreen !== null) await waitJob(prescreen.job_id, 2400000);
  }

  let analysis = null;
  try {
    const { job_id } = await rpc('analysis.start', { project_id: project.id });
    analysis = await waitJob(job_id, 3600000);
  } catch (error) {
    if (String(error.message).includes('-32202')) {
      console.log('[e2e] 全部集已完成分析，跳过（增量回归）');
    } else if (String(error.message).includes('-32205')) {
      // 导入即自动起分析（scan 后跟进）：拿 jobs.list 的 running 任务等它收口，
      // 不轮询 project.get（大项目上它可能被写锁拖到超时）。
      console.log('[e2e] 该项目已有进行中的分析任务，等它收口');
      const { jobs: activeJobs } = await rpc('jobs.list', { active_only: true });
      const running = activeJobs.find((job) => job.type === 'analysis');
      if (running === undefined) throw new Error('找不到进行中的分析任务');
      analysis = await waitJob(running.id, 3600000);
    } else {
      throw error;
    }
  }
  if (analysis !== null) {
    console.log(`[e2e] 分析: ${analysis.status}`);
    if (analysis.status !== 'completed') failures += 1;
  }

  const { job_id: genJob } = await rpc('narration.plan_variants', {
    project_id: project.id,
    modes,
    k: 1,
  });
  const gen = await waitJob(genJob, 1800000);
  console.log(`[e2e] 编排: ${gen.status}`);
  if (gen.status !== 'completed') failures += 1;

  const plans = await rpc('narration.list_plans', { project_id: project.id });
  const byMode = new Map();
  for (const plan of plans) {
    const existing = byMode.get(plan.narration_mode);
    if (existing === undefined || plan.created_at > existing.created_at) byMode.set(plan.narration_mode, plan);
  }
  for (const mode of modes) {
    const plan = byMode.get(mode);
    if (plan === undefined) continue;
    const submitted = await rpc('export.submit', { plan_ids: [plan.id] });
    if (submitted.rejected.length > 0) {
      console.log(`[e2e] 导出 ${mode}: 拒绝 —— ${submitted.rejected[0].reason}`);
      failures += 1;
      continue;
    }
    const result = await waitJob(submitted.exports[0].job_id, 1800000);
    console.log(`[e2e] 导出 ${mode}: ${result.status}`);
    if (result.status !== 'completed') failures += 1;
  }

  const exportsList = await rpc('export.list', { project_id: project.id });
  const completed = exportsList.filter((e) => e.status === 'completed').length;
  console.log(`[e2e] 累计完成导出: ${completed}（服务错误日志 ${failures} 条）`);
  await rpc('system.shutdown', {}).catch(() => {});
  // 退出码即门禁：红灯必须红着出去，不能只打印 failures 后假装成功
  setTimeout(() => process.exit(failures > 0 ? 1 : 0), 500);
}

main().catch((error) => {
  console.error('[e2e] 失败:', error);
  process.exit(1);
});
