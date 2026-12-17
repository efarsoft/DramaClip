/** 一键引导的推荐选择：纯函数，不发 RPC（测试直 import）。
 *
 * 本地识别已统一到 audio.cpp（MOSS Transcribe Diarize）：一键链 = 语音运行时 + 单模型包。
 */
import type { ModelInfo } from '@dramaclip/protocol';

export const RECOMMENDED_CHAIN: readonly string[] = ['audiocpp-moss-asr'];

/** 推荐链上第一个未装的模型；链全装完 → null（无需再装）。 */
export function nextChainCandidate(models: readonly ModelInfo[] | null): ModelInfo | null {
  const byId = new Map((models ?? []).filter((m) => m.kind === 'asr').map((m) => [m.model_id, m]));
  for (const id of RECOMMENDED_CHAIN) {
    const model = byId.get(id);
    if (model !== undefined && model.status !== 'installed') return model;
  }
  if (RECOMMENDED_CHAIN.some((id) => byId.has(id))) return null;
  const fallback = (models ?? []).find((m) => m.kind === 'asr' && m.status !== 'installed');
  return fallback ?? null;
}