#!/usr/bin/env node
/**
 * 核心回归一键门禁：用一组小而关键的测试保护任务、契约、分析、规划、导出与安全链路。
 * 用法：
 *   npm run test:core
 *   npm run test:core -- --frontend-only
 *   npm run test:core -- --service-only
 *   npm run test:core -- --skip-static
 */
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = path.resolve(fileURLToPath(import.meta.url), '..', '..');
const args = new Set(process.argv.slice(2));
const frontendOnly = args.has('--frontend-only');
const serviceOnly = args.has('--service-only');
const skipStatic = args.has('--skip-static');

if (args.has('--help')) {
  console.log('用法：npm run test:core [--frontend-only | --service-only] [--skip-static]');
  process.exit(0);
}

const results = [];
const npmCli = process.env.npm_execpath;
const npmCommand = npmCli
  ? process.execPath
  : process.platform === 'win32'
    ? 'npm.cmd'
    : 'npm';
const npmPrefix = npmCli ? [npmCli] : [];

function run(label, command, commandArgs, cwd) {
  const started = Date.now();
  console.log(`\n[core] ${label}`);
  const result = spawnSync(command, commandArgs, {
    cwd,
    stdio: 'inherit',
    shell: process.platform === 'win32' && /\.(cmd|bat)$/i.test(command),
  });
  const ok = result.status === 0;
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  results.push({ label, ok, seconds });
  if (!ok) {
    console.error(`[core] ✗ ${label}（${seconds}s）`);
    if (result.error) console.error(result.error.message);
  } else {
    console.log(`[core] ✓ ${label}（${seconds}s）`);
  }
  return ok;
}

function pythonCommand() {
  const candidates = [
    path.join(repoRoot, 'service', '.venv', 'Scripts', 'python.exe'),
    path.join(repoRoot, '.venv', 'Scripts', 'python.exe'),
    path.join(repoRoot, 'service', '.venv', 'bin', 'python'),
    path.join(repoRoot, '.venv', 'bin', 'python'),
  ];
  return candidates.find((candidate) => existsSync(candidate)) ?? 'python';
}

function runFrontend() {
  if (!skipStatic) {
    run('frontend lint', npmCommand, [...npmPrefix, 'run', 'lint'], repoRoot);
    run('frontend typecheck', npmCommand, [...npmPrefix, 'run', 'typecheck'], repoRoot);
  }
  run(
    'frontend core tests',
    npmCommand,
    [...npmPrefix, 'run', 'test:core', '--workspace', '@dramaclip/desktop'],
    repoRoot,
  );
  run('agent skill links', npmCommand, [...npmPrefix, 'run', 'test:skills'], repoRoot);
  run('docs file references', pythonCommand(), ['scripts/verify_docs.py'], repoRoot);
}

function runService() {
  const python = pythonCommand();
  const serviceDir = path.join(repoRoot, 'service');
  if (!skipStatic) {
    run('service ruff', python, ['-m', 'ruff', 'check', 'dramaclip/'], serviceDir);
    run('service mypy', python, ['-m', 'mypy', 'dramaclip/'], serviceDir);
  }
  run(
    'service core tests',
    python,
    [
      '-m',
      'pytest',
      '-q',
      'tests/infra/test_jobs.py',
      'tests/api/test_jobs_clear.py',
      'tests/transport/test_contract_sync.py',
      'tests/transport/test_result_shapes.py',
      // 分层方向守卫：flows 反向依赖 api 即红（装配上下文/作业壳已下沉）
      'tests/test_layering.py',
      'tests/transport/test_docs_truth.py',
      'tests/transport/test_rpc.py',
      'tests/transport/test_dispatcher.py',
      'tests/transport/test_connection.py',
      'tests/test_service_app_handshake.py',
      'tests/api/test_agent_gateway.py',
      'tests/api/test_agent_gateway_boundaries.py',
      'tests/api/test_agent_gateway_produce_chain.py',
      'tests/tools/test_agent_server.py',
      'tests/infra/storage/test_startup_recovery.py',
      'tests/infra/storage/test_db.py',
      'tests/infra/test_line_budget.py',
      'tests/infra/test_comments.py',
      'tests/infra/test_secrets.py',
      'tests/infra/test_redaction.py',
      // 出片链路的网络基座：代理回退/直连重试/HTTPS 守卫都在这里，
      // 漏出清单会让「本地绿、CI 红」（2026-12-09 审查 §4-P0-1 实证）。
      'tests/infra/test_net.py',
      'tests/infra/test_atomic_file.py',
      'tests/infra/test_logging.py',
      'tests/engines/test_llm_trace.py',
      'tests/engines/test_llm_trace_safety.py',
      'tests/api/test_tools.py',
      'tests/api/test_tools_cleanup.py',
      'tests/engines/semantic/test_llm_client.py',
      'tests/engines/exporter/test_segment_command_snapshot.py',
      'tests/engines/exporter/test_segment_resume.py',
      'tests/api/test_export_submit.py',
      'tests/api/test_export_audit.py',
      'tests/api/test_export_selfcheck.py',
      'tests/api/test_export_degraded.py',
      'tests/api/test_analysis_resilience.py',
      'tests/engines/analysis/test_openai_compat_asr.py',
      'tests/engines/analysis/test_paraformer.py',
      'tests/engines/analysis/test_runtime.py',
      'tests/engines/analysis/test_funasr_worker_bridge.py',
      'tests/engines/analysis/test_diarize_small_sample.py',
      'tests/engines/analysis/test_hotwords.py',
      'tests/engines/narration/test_angles.py',
      'tests/engines/narration/test_tts_cache.py',
      'tests/engines/tts/test_cache_identity.py',
      'tests/engines/music/test_cloud_engine.py',
      'tests/infra/test_packaging_guard.py',
      'tests/infra/test_ci_contract.py',
      'tests/tools/test_quality_eval.py',
      'tests/tools/test_rule_coverage.py',
      'tests/tools/test_rule_false_positive.py',
      'tests/tools/test_rule_false_positive_review.py',
      'tests/tools/test_model_licenses.py',
    ],
    serviceDir,
  );
}

if (!serviceOnly) runFrontend();
if (!frontendOnly) runService();

console.log('\n[core] 结果汇总');
for (const item of results) {
  console.log(`  ${item.ok ? '✓' : '✗'} ${item.label}（${item.seconds}s）`);
}
const failed = results.filter((item) => !item.ok);
console.log(`\n[core] ${results.length - failed.length}/${results.length} 项通过`);
if (failed.length > 0) process.exitCode = 1;
