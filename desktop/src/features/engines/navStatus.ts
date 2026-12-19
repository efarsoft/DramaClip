/**
 * 引擎二级导航的域状态点：只做展示聚合，判据全部来自 workReadiness / ffmpeg 探测，
 * 不新造就绪口径。可选域（画面理解、配乐）不参与开工管线，恒为 idle——
 * 没启用不等于故障，不发警告色。
 */
import type { EngineTabKey } from './EnginesPage';
import { type ReadinessInput, workReadiness } from './workReadiness';

export type NavTone = 'ok' | 'warn' | 'bad' | 'idle';

export type EngineNavDots = Partial<Record<EngineTabKey, NavTone>>;

/**
 * 计算七个页签的导航点：
 * - 文案模型是解说模式的硬前置，未配置给 bad；
 * - 转写/配音未就绪多为待自检或缺模型，给 warn（不冒充红，也不发绿）；
 * - 总览聚合任一管线环节未就绪；运行环境只反映内置渲染底座（FFmpeg）是否在位，
 *   GPU/运行时槽位的细项异常在运行环境页内治理，导航点不替代那层诊断；
 * - 画面理解/配乐为可选域，恒 idle。
 */
export function engineNavDots(input: ReadinessInput): EngineNavDots {
  const steps = workReadiness(input);
  const toneOf = (key: 'asr' | 'llm' | 'tts'): NavTone => {
    const step = steps.find((item) => item.key === key);
    if (step?.ok === true) return 'ok';
    return key === 'llm' ? 'bad' : 'warn';
  };
  const pipelineBlocked = steps.some((step) => !step.ok);
  return {
    overview: pipelineBlocked ? 'warn' : 'ok',
    runtime: input.ffmpegVersion !== '' ? 'ok' : 'idle',
    llm: toneOf('llm'),
    asr: toneOf('asr'),
    tts: toneOf('tts'),
    vision: 'idle',
    music: 'idle',
  };
}
