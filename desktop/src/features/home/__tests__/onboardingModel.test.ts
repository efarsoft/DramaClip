/** 一键引导推荐选择的纯函数钉：推荐链已收口到 audio.cpp + MOSS 单模型包。 */
import { describe, expect, it } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import { nextChainCandidate, RECOMMENDED_CHAIN } from '../onboardingModel';

function asr(modelId: string, status: string): ModelInfo {
  return {
    model_id: modelId,
    kind: 'asr',
    engine: 'audiocpp',
    repo_id: '',
    name: modelId,
    required: false,
    status,
    engine_ready: true,
  };
}

describe('nextChainCandidate', () => {
  it('链首未装：返回 audiocpp-moss-asr', () => {
    expect(RECOMMENDED_CHAIN).toEqual(['audiocpp-moss-asr']);
    expect(nextChainCandidate([asr('audiocpp-moss-asr', 'not_installed')])?.model_id).toBe(
      'audiocpp-moss-asr',
    );
  });

  it('链全装完：null（无需再装）', () => {
    const models = RECOMMENDED_CHAIN.map((id) => asr(id, 'installed'));
    expect(nextChainCandidate(models)).toBeNull();
  });

  it('链上 id 一个都不在（登记变更）：回退第一个未装 ASR 模型', () => {
    const models = [asr('other-asr', 'not_installed')];
    expect(nextChainCandidate(models)?.model_id).toBe('other-asr');
  });

  it('清单未回（null）：null（宿主回退跳转）', () => {
    expect(nextChainCandidate(null)).toBeNull();
  });

  it('全部装完（含链外 ASR）：null', () => {
    const models = [...RECOMMENDED_CHAIN.map((id) => asr(id, 'installed')), asr('other-asr', 'installed')];
    expect(nextChainCandidate(models)).toBeNull();
  });
});