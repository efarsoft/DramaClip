/** 云端能力域的形态差异（组件文件之外的一处真相，供弹窗与配置段共用）。 */

/**
 * ASR/TTS 的地址是端点形态开关：留空=百炼 SDK 固定端点，填了=OpenAI 兼容
 * 端点。判定只用于文案/提示，不再拿它隐藏地址框——地址现在有真实生效路径。
 */
export function isFixedEndpointDefault(domain: string, baseUrl: string): boolean {
  return (domain === 'asr_cloud' || domain === 'tts_cloud') && baseUrl.trim() === '';
}

/** TTS 配置的端点形态 → 引擎（与后端 tts.endpoint.tts_engine_for_endpoint 同一口径）。 */
export function ttsCloudEngineOf(baseUrl: string): 'cosyvoice_cloud' | 'openai_compat' {
  return baseUrl.trim() !== '' ? 'openai_compat' : 'cosyvoice_cloud';
}
