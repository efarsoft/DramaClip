/** 云端能力域的形态差异（组件文件之外的一处真相，供弹窗与配置段共用）。 */

/** 与后端 infra/dashscope_endpoint.py 同一口径：留空或百炼专属域名 = 原生。 */
function isBailianNativeUrl(baseUrl: string): boolean {
  const raw = baseUrl.trim();
  if (raw === '') return true;
  try {
    const host = new URL(raw).hostname.toLowerCase();
    return (
      host === 'maas.aliyuncs.com' ||
      host.endsWith('.maas.aliyuncs.com') ||
      host === 'dashscope.aliyuncs.com' ||
      host.endsWith('.dashscope.aliyuncs.com') ||
      host === 'dashscope-intl.aliyuncs.com' ||
      host === 'dashscope-us.aliyuncs.com'
    );
  } catch {
    return false;
  }
}

/**
 * ASR/TTS 的地址是端点形态开关：百炼原生地址（含留空）走百炼原生接口，
 * 其余走 OpenAI 兼容端点。判定只用于文案/提示，不再拿它隐藏地址框。
 */
export function isFixedEndpointDefault(domain: string, baseUrl: string): boolean {
  return (domain === 'asr_cloud' || domain === 'tts_cloud') && baseUrl.trim() === '';
}

/** TTS 配置的端点形态 → 引擎（与后端 factory.cloud_engine_for_endpoint 同一口径）。 */
export function ttsCloudEngineOf(baseUrl: string): 'cosyvoice_cloud' | 'openai_compat' {
  return isBailianNativeUrl(baseUrl) ? 'cosyvoice_cloud' : 'openai_compat';
}
