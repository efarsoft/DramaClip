/** 云端能力域的形态差异（组件文件之外的一处真相，供弹窗与配置段共用）。 */

/**
 * 该域是否由服务商 SDK 固定端点——接口地址在这里没有生效路径。
 * 口径与后端 engine_configs._DOMAIN_FIELDS 同一份：那边拒收，这边就不给填。
 * tts_cloud 的地址有真实生效路径（留空=百炼 SDK 端点，填了=OpenAI 兼容端点），
 * 因此不再属于本判定——地址框要给，值留空即可走百炼。
 */
export function usesSdkEndpoint(domain: string): boolean {
  return domain === 'asr_cloud';
}

/** tts_cloud 配置的端点形态 → 引擎（与后端 factory.cloud_engine_for_endpoint 同一口径）。 */
export function ttsCloudEngineOf(baseUrl: string): 'cosyvoice_cloud' | 'openai_compat' {
  return baseUrl !== '' ? 'openai_compat' : 'cosyvoice_cloud';
}
