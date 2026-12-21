// @vitest-environment node
/** RPC 调用预算表守卫：超时按方法给，且表里不许留拼错的死项。 */
import { describe, expect, it } from 'vitest';
import { METHOD_NAMES } from '@dramaclip/protocol';
import { DEFAULT_RPC_TIMEOUT_MS, timeoutFor, timeoutEntries } from './rpc-timeouts';

describe('timeoutFor', () => {
  it('未登记的方法吃默认 30s（挂死的调用要尽快浮出来）', () => {
    expect(timeoutFor('system.ping')).toBe(DEFAULT_RPC_TIMEOUT_MS);
    expect(timeoutFor('not_a_method')).toBe(DEFAULT_RPC_TIMEOUT_MS);
  });

  it('扫集/规划/TTS 这类长活拿到更长预算', () => {
    expect(timeoutFor('project.scan_episodes')).toBeGreaterThanOrEqual(120_000);
    expect(timeoutFor('narration.plan_variants')).toBeGreaterThanOrEqual(120_000);
    expect(timeoutFor('tts.auto_voice')).toBeGreaterThanOrEqual(120_000);
    // CPU 兜底的大模型自检要覆盖冷载+合成+排队，不能低于服务端合成上限量级。
    expect(timeoutFor('engines.selftest')).toBeGreaterThanOrEqual(600_000);
  });

  it('表里每个方法名都是协议里的 RPC（拼错即永不生效）', () => {
    const known = new Set<string>(METHOD_NAMES);
    for (const [method] of timeoutEntries()) {
      expect(known.has(method), `${method} 不在 METHOD_NAMES 里`).toBe(true);
    }
  });
});
