#!/usr/bin/env node
/**
 * Sidecar 打包冒烟（W14 回归工具）：验证 PyInstaller 产物可独立运行——
 * 握手 → ping → 预设（DRAMACLIP_RESOURCES_DIR 注入）→ 模型清单 →
 * 合成视频预筛（ffmpeg + 分析引擎导入链）→ 精转作业里的 OCR 字幕通道 →
 * 曲库测 BPM（librosa 懒加载链）→ 优雅退出。
 * 用法：node scripts/verify_sidecar.mjs
 */
import net from 'node:net';
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = path.resolve(fileURLToPath(import.meta.url), '..', '..');
const sidecar = path.join(repoRoot, 'resources', 'dramaclip-service', 'dramaclip-service.exe');
const ffmpeg = path.join(repoRoot, 'resources', 'ffmpeg', 'ffmpeg.exe');
const port = 51891;
const token = 'sidecar'.padEnd(64, '0');

let send = null;
let buffer = '';
const pending = new Map();
let nextId = 0;
const childProcesses = [];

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
    console.log('[sidecar] 握手 OK:', msg.service_version);
    // 协议版本必须回传整数：服务端 2026-12-05 起拒收不带 protocol_version 的确认帧
    //（与 @dramaclip/protocol 的 PROTOCOL_VERSION 同值；service/tests/infra/test_ci_contract.py 对账）
    send({ type: 'hello-ack', app_version: 'sidecar-smoke', protocol_version: 1 });
    return;
  }
  if (msg.id !== undefined && pending.has(msg.id)) {
    const entry = pending.get(msg.id);
    pending.delete(msg.id);
    clearTimeout(entry.timer);
    if (msg.error) entry.reject(new Error(`[${msg.error.code}] ${msg.error.message}`));
    else entry.resolve(msg.result);
  }
}

function rpc(method, params = {}, timeoutMs = 120000) {
  return new Promise((resolve, reject) => {
    if (typeof send !== 'function') {
      reject(new Error(`服务未连接，无法调用 ${method}（sidecar 可能在启动时崩溃）`));
      return;
    }
    nextId += 1;
    const id = `sc-${nextId}`;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`RPC 超时: ${method}`));
    }, timeoutMs);
    pending.set(id, { resolve, reject, timer });
    send({ jsonrpc: '2.0', id, method, params });
  });
}

function makeSampleVideo(dir, name) {
  const out = path.join(dir, name);
  execFileSync(ffmpeg, [
    '-y', '-f', 'lavfi', '-i', 'testsrc2=duration=3:size=320x640:rate=15',
    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
    '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-c:a', 'aac', out,
  ], { stdio: 'pipe' });
  return out;
}

/** 带鼓点的小样：底鼓每 0.5 秒一记（120 BPM）上面叠一个音调——给曲库测 BPM 用。 */
function makeBeatTrack(dir) {
  const out = path.join(dir, 'smoke-beat.ogg');
  // 表达式里的逗号要转义，否则被当成滤镜选项分隔符
  execFileSync(ffmpeg, [
    '-y', '-f', 'lavfi', '-i',
    'aevalsrc=0.6*lt(mod(t\\,0.5)\\,0.03)+0.2*sin(2*PI*440*t):s=22050:d=6',
    '-c:a', 'libvorbis', out,
  ], { stdio: 'pipe' });
  return out;
}

/** 等 scan 内部 autostart 起的预筛作业到终态（全自动流水线时代：扫完即开工）。 */
async function waitPrescreenJob(projectId, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const { jobs } = await rpc('jobs.list', { limit: 20 });
    const hit = jobs.find(
      (j) => j.ref_id === projectId && j.type === 'prescreen'
        && ['completed', 'failed', 'cancelled'].includes(j.status),
    );
    if (hit) return hit;
    if (Date.now() > deadline) throw new Error('autostart 预筛作业超时');
    await new Promise((r) => setTimeout(r, 500));
  }
}

/** 预筛放行后 autostart 起的精转作业到终态。无模型环境它必然失败（「未找到本地
 *  Whisper 模型」），但失败之前必经全剧挖掘——OCR 字幕通道正是在那一步真跑的。 */
async function waitAnalysisJob(projectId, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const { jobs } = await rpc('jobs.list', { limit: 20 });
    const hit = jobs.find(
      (j) => j.ref_id === projectId && j.type === 'analysis'
        && ['completed', 'failed', 'cancelled'].includes(j.status),
    );
    if (hit) return hit;
    if (Date.now() > deadline) throw new Error('autostart 精转作业超时');
    await new Promise((r) => setTimeout(r, 500));
  }
}

/**
 * OCR 字幕通道在分析里「失败不阻塞主链路」，只留一行告警——2026-12-08 导出打包时
 * 它带着这行告警照样通过了冒烟（rapidocr 包内数据没随包），用户侧则是字幕 OCR 静默
 * 失效、原片硬字幕擦不掉。所以冒烟必须读到「走到了这一步」且没有失败留痕。
 * 标记与服务端日志原文逐字一致（service/tests/infra/test_ci_contract.py 对账）。
 */
const OCR_STAGE_MARK = '全剧挖掘（字幕OCR/热词）耗时';
const OCR_FAILURE_MARKS = ['OCR 字幕通道失败', 'OCR 字幕通道不可用'];
const ocrStage = { reached: false, failure: '' };

/** sidecar 输出原样转发，同时按行盯住上面几个标记。 */
function tapSidecarOutput(stream, mirror) {
  let pending = '';
  stream.setEncoding('utf8');
  stream.on('data', (chunk) => {
    mirror.write(chunk);
    pending += chunk;
    let idx = pending.indexOf('\n');
    while (idx >= 0) {
      const line = pending.slice(0, idx);
      pending = pending.slice(idx + 1);
      if (line.includes(OCR_STAGE_MARK)) ocrStage.reached = true;
      const hit = OCR_FAILURE_MARKS.find((mark) => line.includes(mark));
      if (hit) ocrStage.failure = line.trim();
      idx = pending.indexOf('\n');
    }
  });
}

function check(name, ok, detail = '') {
  console.log(`  ${ok ? '✓' : '✗'} ${name}${detail ? ` — ${detail}` : ''}`);
  if (!ok) process.exitCode = 1;
}

async function main() {
  const work = mkdtempSync(path.join(tmpdir(), 'dc-sidecar-'));
  const dataDir = path.join(work, 'data');
  await new Promise((resolve) => server.listen(port, '127.0.0.1', resolve));
  console.log('[sidecar] 产物:', sidecar);

  const child = spawn(sidecar, [], {
    env: {
      ...process.env,
      DRAMACLIP_SERVICE_ADDRESS: `127.0.0.1:${port}`,
      DRAMACLIP_AUTH_TOKEN: token,
      DRAMACLIP_DATA_DIR: dataDir,
      DRAMACLIP_RESOURCES_DIR: path.join(repoRoot, 'resources'),
      PYTHONUNBUFFERED: '1',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  childProcesses.push(child);
  tapSidecarOutput(child.stdout, process.stdout);
  tapSidecarOutput(child.stderr, process.stderr);
  await new Promise((r) => setTimeout(r, 8000)); // onedir 冷启动

  const ping = await rpc('system.ping');
  check('system.ping', typeof ping.service_version === 'string', ping.service_version);

  const presets = await rpc('subtitle.list_presets');
  check('subtitle.list_presets（资源目录注入）', Array.isArray(presets) && presets.length >= 3,
    `${presets.length} 套`);

  const models = await rpc('models.list');
  check('models.list', Array.isArray(models) && models.length > 0, `${models.length} 个模型项`);

  // E-2 瘦身断言（fs 层）：主包零 torch 系目录；PYZ 层由 build-service.py 的
  // ZlibArchiveReader 断言守（本脚本只做便宜的目录级复核）。
  const internalDir = path.join(repoRoot, 'resources', 'dramaclip-service', '_internal');
  const torchLeftovers = ['torch', 'transformers', 'funasr', 'kokoro', 'misaki']
    .filter((name) => existsSync(path.join(internalDir, name)));
  check('主包零 torch 系（E-2）', torchLeftovers.length === 0,
    torchLeftovers.length ? `仍存在: ${torchLeftovers.join(', ')}` : '_internal 无 torch 系目录');

  const runtimeBase = path.join(repoRoot, 'resources', 'runtime-base');
  const pythonRoot = path.join(runtimeBase, 'python');
  const pythonExe = existsSync(path.join(pythonRoot, 'python.exe'))
    ? path.join(pythonRoot, 'python.exe')
    : (existsSync(pythonRoot)
      ? readdirSync(pythonRoot, { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .map((entry) => path.join(pythonRoot, entry.name, 'python.exe'))
        .find((candidate) => existsSync(candidate))
      : undefined);
  const runtimeFiles = [
    path.join(runtimeBase, 'uv.exe'),
    path.join(runtimeBase, 'uv-LICENSE-MIT'),
    path.join(runtimeBase, 'uv-LICENSE-APACHE'),
    path.join(runtimeBase, 'manifest.json'),
    pythonExe,
    ...['indextts-src.zip', 'cosyvoice-src.zip', 'matcha.tar.gz', 'acestep-src.zip']
      .map((name) => path.join(runtimeBase, 'archives', name)),
  ].filter(Boolean);
  check('内置基础运行资源齐全', runtimeFiles.length === 9 && runtimeFiles.every(existsSync),
    `${runtimeFiles.length}/9`);
  const gpuLeftovers = ['torch', 'CUDA', 'cuda', 'XPU', 'xpu']
    .filter((name) => existsSync(path.join(runtimeBase, name)));
  check('基础运行资源不含 GPU 变体', gpuLeftovers.length === 0,
    gpuLeftovers.length ? `仍存在: ${gpuLeftovers.join(', ')}` : '仅 uv/Python/源码归档');
  if (pythonExe) {
    const version = execFileSync(pythonExe, ['-c', 'import sys; print(sys.version_info[:2])'], { encoding: 'utf8' }).trim();
    check('内置 Python 3.11 可执行', version === '(3, 11)', version);
  }

  // 全自动流水线（扫完即开工）时代：阈值钉 1 + 两段样例 → 集数 2 > 1，scan 内部的
  // autostart 必走预筛分支（预筛只吃 ffmpeg 与引擎导入链，无模型也能完成，正是
  // 冒烟要验的链路）。单集时阈值最小也是 1，1≤1 恒走全量分析——无模型环境必失败。
  // 旧「自己再调一次 analysis.prescreen」在 autostart 把集挪出 pending 后必撞
  // 「没有待预筛的集」（CI 首次真跑实证）。
  //
  // 2026-12-09 起「首扫预检」把缺识别模型挡在投递之前（分析路径 -32209、自动路径
  // 只留一条「先去引擎中心下载」的 warn 且不投作业）：冒烟用的是全新 data 目录、必然
  // 没有权重，不显式绕开就一个作业都不会起，扫集后只能超时。这里把 ASR 指到云端
  // ——预检对云端引擎放行，精转照常开跑，无 Key 时按分档失败，正好还是旧口径那句
  // 「无模型环境它必然失败」；而 OCR/挖掘链跑在 ASR 之前，覆盖不受影响。
  await rpc('settings.update', { values: { 'asr.engine': 'dashscope_cloud' } });
  await rpc('settings.update', { values: { 'analysis.full_threshold': 1 } });
  makeSampleVideo(work, 'sample-01.mp4');
  makeSampleVideo(work, 'sample-02.mp4');
  const project = await rpc('project.create', { name: 'sidecar-smoke', source_path: work });
  await rpc('project.scan_episodes', { project_id: project.id });
  const job = await waitPrescreenJob(project.id, 180000);
  check('analysis 预筛链（ffmpeg+引擎导入，autostart）', job.status === 'completed', `status=${job.status}`);

  const analysis = await waitAnalysisJob(project.id, 120000);
  await new Promise((r) => setTimeout(r, 1500)); // 管道里的日志行可能比 RPC 回包晚到
  check(
    'OCR 字幕通道在冻结包里可用（精转作业真跑到了字幕抽取）',
    ocrStage.reached && ocrStage.failure === '',
    ocrStage.failure ? ocrStage.failure.slice(-200)
      : (ocrStage.reached ? `精转作业 status=${analysis.status}，字幕抽取无失败留痕`
        : '没走到全剧挖掘这一步'),
  );

  // 懒加载依赖在冻结包里完整：曲库测 BPM 时 librosa 才被导入，它的依赖链深处还有
  // 静态分析看不见的模块（unittest 曾躺在体积排除表里）——冻结包里曲库 BPM 与床曲
  // 首拍测量全部静默降级，源码环境却正常（2026-12-09 冻结包实测）。放一首带鼓点的
  // 小样进曲库再全库重扫，BPM 必须测得出。
  const beatDir = path.join(dataDir, 'bgm', 'suspense');
  mkdirSync(beatDir, { recursive: true });
  makeBeatTrack(beatDir);
  await rpc('bgm.rescan', {}, 180000); // 首次调用含 librosa 导入与即时编译
  const library = await rpc('bgm.library');
  const beat = library.tracks.find((t) => path.basename(t.file_path) === 'smoke-beat.ogg');
  check(
    '曲库 BPM 在冻结包里测得出（librosa 懒加载链完整）',
    Boolean(beat) && typeof beat.bpm === 'number' && beat.bpm > 0,
    beat ? `bpm=${beat.bpm}` : '重扫后曲库里没有这首小样',
  );

  const shutdown = await rpc('system.shutdown');
  check('system.shutdown', shutdown.ok === true);
  const exited = await Promise.race([
    new Promise((resolve) => child.once('exit', resolve)),
    new Promise((resolve) => setTimeout(resolve, 5000)),
  ]);
  check('进程优雅退出', exited !== null);

  rmSync(work, { recursive: true, force: true });
  server.close();
  if (process.exitCode === 1) {
    console.log('[sidecar] 冒烟失败');
    process.exit(1);
  }
  console.log('[sidecar] 冒烟全部通过');
  process.exit(0);
}

main().catch((error) => {
  console.error('[sidecar] 冒烟异常:', error.message);
  for (const child of childProcesses) child.kill();
  process.exit(1);
});
