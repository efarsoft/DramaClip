/**
 * 开工就绪度：转写 → 文案 → 配音 → 渲染四环节，每格的结论都由资产状态、设置值与
 * 真实探测到的渲染引擎版本折算而来（红格必须说清「去哪修」）。
 */
import type { ModelInfo, SelftestResults } from '@dramaclip/protocol';
import { isModelFreeEngine, ttsEngineLabel } from './ttsVoices';
import {
  type AssetState,
  type EngineTab,
  type Reports,
  activeAsset,
  assetState,
  reportFor,
  stateLabel,
} from './assetState';

export interface ReadinessStep {
  readonly key: 'asr' | 'llm' | 'tts' | 'render';
  readonly index: string;
  readonly label: string;
  readonly detail: string;
  readonly ok: boolean;
  /** 格子的语义色：缺省按 ok 给绿/红；待自检类用 warn，未配置/不可用用 bad。 */
  readonly tone?: 'ok' | 'warn' | 'bad';
  readonly tab: EngineTab | null;
}

export interface ReadinessInput {
  readonly models: readonly ModelInfo[];
  readonly reports: Reports;
  /** 自检账本：缺省时按「未自检」折算——不发假绿灯，而不是按通过折算。 */
  readonly selftests?: SelftestResults;
  readonly settings: Readonly<Record<string, string>>;
  readonly ffmpegVersion: string;
  /** LLM 引用配置启用态（engine_configs 有启用行即 true）——settings 镜像
   *  与 configs 加载是两条并行 RPC，首开总览时 settings 可能还没回来，
   *  只看 settings 会闪「未配置」；configs 启用态是更稳定的判据。 */
  readonly llmConfigActive?: boolean;
}

/**
 * 只有 ready（校验过 + 自检过）算「能开工」（§10.1 缺陷 4）：
 * 「未校验」「待自检」都不算就绪——文件在 ≠ 能推，没证据就不发绿灯。
 */
const OK_STATES: ReadonlySet<AssetState> = new Set<AssetState>(['ready', 'unsupported']);

function assetStep(
  key: 'asr' | 'tts',
  index: string,
  label: string,
  model: ModelInfo | undefined,
  input: ReadinessInput,
  missingDetail: string,
): ReadinessStep {
  if (model === undefined) {
    return { key, index, label, detail: missingDetail, ok: false, tone: 'warn', tab: key };
  }
  const state = assetState(
    model,
    reportFor(input.reports, model.model_id),
    input.selftests?.[model.model_id],
  );
  // 真跑挂过时不换个词说「就绪」（资产行也会降级成「上次没跑通」），但不拦开工：
  // 一次失败常常是音色或文案的问题，改一下再跑就是，把它当准入门禁会把人锁在门外。
  const failed = state === 'ready' && model.last_run !== undefined && !model.last_run.ok;
  const ready = OK_STATES.has(state);
  const tone: ReadinessStep['tone'] = !ready
    ? state === 'incomplete'
      ? 'bad'
      : 'warn'
    : failed
      ? 'warn'
      : 'ok';
  return {
    key,
    index,
    label,
    detail: failed
      ? `${model.name} · 上次没跑通，出片前先试听一次`
      : `${model.name} · ${stateLabel(state)}`,
    ok: ready,
    tone,
    tab: key,
  };
}

function ttsStep(input: ReadinessInput): ReadinessStep {
  const engine = input.settings['tts.engine'] ?? '';
  if (isModelFreeEngine(engine)) {
    return { key: 'tts', index: '③', label: '配音', detail: `${ttsEngineLabel(engine)} · 免装`, ok: true, tone: 'ok', tab: 'tts' };
  }
  return assetStep(
    'tts',
    '③',
    '配音',
    activeAsset(input.models, 'tts', input.settings),
    input,
    engine === '' ? '未选引擎' : `${ttsEngineLabel(engine)} · 无对应资产`,
  );
}

function asrStep(input: ReadinessInput): ReadinessStep {
  return assetStep(
    'asr',
    '①',
    '转写',
    activeAsset(input.models, 'asr', input.settings),
    input,
    '未选模型',
  );
}

function llmStep(input: ReadinessInput): ReadinessStep {
  const url = input.settings['llm.base_url'] ?? '';
  // settings 镜像与 configs 启用态双判据：settings 没回来但 configs 有启用行
  // 也算已配置（首开总览不再闪「未配置」——两条 RPC 是并行的）
  const ok = url !== '' || input.llmConfigActive === true;
  return {
    key: 'llm',
    index: '②',
    label: '文案',
    detail: ok
      ? `云端 · ${input.settings['llm.model'] ?? '已配置'}`
      : '未配置 · 解说模式不可用',
    ok,
    tone: ok ? 'ok' : 'bad',
    tab: 'llm',
  };
}

function renderStep(input: ReadinessInput): ReadinessStep {
  const ok = input.ffmpegVersion !== '';
  return {
    key: 'render',
    index: '④',
    label: '渲染',
    detail: ok ? `ffmpeg ${input.ffmpegVersion}` : '渲染引擎不可用',
    ok,
    tone: ok ? 'ok' : 'bad',
    tab: null,
  };
}

/** 四格：缺一格就红，红格带着「去哪修」。 */
export function workReadiness(input: ReadinessInput): ReadinessStep[] {
  return [asrStep(input), llmStep(input), ttsStep(input), renderStep(input)];
}
