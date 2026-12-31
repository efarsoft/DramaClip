/** 云端能力域的渠道形态与候选模型。
 *
 * 渠道只负责协议/Base URL 和推荐模型；具体模型始终可手填或从服务端拉取，
 * 不把模型版本当成服务商下拉里的互斥渠道。 */

/** 与后端 infra/dashscope_endpoint.py 同一口径：留空或百炼专属域名 = 原生。 */
export function isBailianNativeUrl(baseUrl: string): boolean {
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

/** ASR/TTS 的地址是端点形态开关：百炼原生地址（含留空）走百炼原生接口。 */
export function isNativeSpeechBase(domain: string, baseUrl: string): boolean {
  return (
    (domain === 'asr_cloud' || domain === 'tts_cloud') &&
    isBailianNativeUrl(baseUrl)
  );
}

/** 兼容旧调用名：仅空地址曾被称为“固定端点”；业务空间域名同样是百炼原生。 */
export function isFixedEndpointDefault(domain: string, baseUrl: string): boolean {
  return isNativeSpeechBase(domain, baseUrl);
}

/** TTS 配置的端点形态 → 引擎（与后端 factory.cloud_engine_for_endpoint 同一口径）。 */
export function ttsCloudEngineOf(baseUrl: string): 'cosyvoice_cloud' | 'openai_compat' {
  return isBailianNativeUrl(baseUrl) ? 'cosyvoice_cloud' : 'openai_compat';
}

export interface CloudModelOption {
  readonly value: string;
  readonly label?: string;
}

export interface CloudChannel {
  readonly id: string;
  /** 渠道/协议名称，不绑定某个具体模型版本。 */
  readonly label: string;
  /** 新建该渠道时的默认配置名；用户改过名称后不再覆盖。 */
  readonly defaultName: string;
  readonly baseUrl: string;
  /** 仅作为新建时的推荐值；编辑和手填模型不受限。 */
  readonly defaultModel: string;
  readonly models?: readonly CloudModelOption[];
  readonly hint?: string;
}

const BAILIAN_ASR_HINT =
  '百炼原生短音频接口：qwen-audio-3.1-asr-flash 支持句/字时间戳与说话人分离；filetrans 等异步文件转写模型需要单独的文件 URL/轮询适配器。';
const OPENAI_ASR_HINT =
  '按标准 /audio/transcriptions 接入：Whisper 系通常有字级时间戳；SenseVoice 等只回文本时，时间轴按停顿切片，且没有服务端说话人分离。';

export const CLOUD_CHANNELS: Record<string, readonly CloudChannel[]> = {
  asr_cloud: [
    {
      id: 'bailian-native',
      label: '阿里百炼原生（短音频 / 说话人分离）',
      defaultName: '阿里百炼 ASR',
      baseUrl: '',
      defaultModel: 'qwen-audio-3.1-asr-flash',
      models: [{ value: 'qwen-audio-3.1-asr-flash', label: 'qwen-audio-3.1-asr-flash（推荐）' }],
      hint: BAILIAN_ASR_HINT,
    },
    {
      id: 'groq-openai',
      label: 'Groq（OpenAI 兼容音频端点）',
      defaultName: 'Groq Whisper',
      baseUrl: 'https://api.groq.com/openai/v1',
      defaultModel: 'whisper-large-v3-turbo',
      models: [{ value: 'whisper-large-v3-turbo' }],
      hint: OPENAI_ASR_HINT,
    },
    {
      id: 'siliconflow-openai',
      label: '硅基流动（OpenAI 兼容音频端点）',
      defaultName: '硅基流动 SenseVoice',
      baseUrl: 'https://api.siliconflow.cn/v1',
      defaultModel: 'FunAudioLLM/SenseVoiceSmall',
      models: [{ value: 'FunAudioLLM/SenseVoiceSmall' }],
      hint: OPENAI_ASR_HINT,
    },
    {
      id: 'openai',
      label: 'OpenAI（标准音频转写端点）',
      defaultName: 'OpenAI Whisper',
      baseUrl: 'https://api.openai.com/v1',
      defaultModel: 'whisper-1',
      models: [{ value: 'whisper-1' }],
      hint: OPENAI_ASR_HINT,
    },
    {
      id: 'openai-custom',
      label: '其他 OpenAI 兼容渠道',
      defaultName: '自定义 ASR 端点',
      baseUrl: '',
      defaultModel: '',
      hint: '请填写完整 API 地址（通常到 /v1）和模型 ID；可先拉取渠道模型列表。',
    },
  ],
  tts_cloud: [
    {
      id: 'bailian-native',
      label: '阿里百炼原生（CosyVoice / Qwen TTS）',
      defaultName: '阿里百炼 TTS',
      baseUrl: '',
      defaultModel: 'cosyvoice-v3-flash',
      models: [
        { value: 'cosyvoice-v3-flash', label: 'cosyvoice-v3-flash（推荐）' },
        { value: 'qwen3-tts-flash', label: 'qwen3-tts-flash（Qwen3 音色）' },
        { value: 'qwen-audio-3.1-tts-flash', label: 'qwen-audio-3.1-tts-flash' },
        { value: 'qwen-audio-3.0-tts-flash', label: 'qwen-audio-3.0-tts-flash' },
        { value: 'cosyvoice-v2', label: 'cosyvoice-v2（稳定）' },
        {
          value: 'cosyvoice-v3.5-flash',
          label: 'cosyvoice-v3.5-flash（需复刻/设计音色 ID）',
        },
      ],
    },
    {
      id: 'siliconflow-openai',
      label: '硅基流动（OpenAI 兼容语音端点）',
      defaultName: '硅基流动 CosyVoice',
      baseUrl: 'https://api.siliconflow.cn/v1',
      defaultModel: 'FunAudioLLM/CosyVoice2-0.5B',
      models: [{ value: 'FunAudioLLM/CosyVoice2-0.5B' }],
    },
    {
      id: 'openai-custom',
      label: '其他 OpenAI 兼容渠道',
      defaultName: '自定义 TTS 端点',
      baseUrl: '',
      defaultModel: '',
      hint: '请填写完整 API 地址（通常到 /v1）和模型 ID。',
    },
  ],
  image: [
    {
      id: 'bailian-compatible',
      label: '阿里百炼（OpenAI 兼容视觉端点）',
      defaultName: '阿里百炼视觉模型',
      baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      defaultModel: 'qwen3-vl-plus',
      models: [
        { value: 'qwen3-vl-plus', label: 'qwen3-vl-plus（EP7 实测较快）' },
        { value: 'qwen3.8-flash', label: 'qwen3.8-flash' },
        { value: 'qwen3.7-flash', label: 'qwen3.7-flash' },
        { value: 'qwen3.5-plus', label: 'qwen3.5-plus' },
        { value: 'qwen3.8-max', label: 'qwen3.8-max' },
      ],
      hint: '模型名可直接修改，也可拉取当前 Key 可用列表；不同模型的 JSON 稳定性和速度需以同集 A/B 为准。',
    },
    {
      id: 'openai-custom',
      label: '其他 OpenAI 兼容视觉渠道',
      defaultName: '自定义视觉端点',
      baseUrl: '',
      defaultModel: '',
      hint: '请填写支持 chat/completions 图片消息的 OpenAI 兼容地址和视觉模型 ID。',
    },
  ],
  image_gen: [
    {
      id: 'openai-images',
      label: 'OpenAI（图片生成端点）',
      defaultName: 'OpenAI 图片生成',
      baseUrl: 'https://api.openai.com/v1',
      defaultModel: 'gpt-image-1',
      models: [{ value: 'gpt-image-1', label: 'gpt-image-1（推荐）' }],
      hint: '按标准 /images/edits 与 /images/generations 接入，返回 b64_json 或图片 URL；只在导出成片时生成 AI 备选封面。',
    },
    {
      id: 'openai-custom',
      label: '其他 OpenAI 兼容图片渠道',
      defaultName: '自定义图片生成端点',
      baseUrl: '',
      defaultModel: '',
      hint: '请填写支持 /images/edits 与 /images/generations 的 OpenAI 兼容地址（通常到 /v1）和图片模型 ID。',
    },
  ],
  music_cloud: [
    {
      id: 'bailian-workspace',
      label: '阿里百炼 Fun-Music（Workspace 端点）',
      defaultName: '阿里百炼 Fun-Music',
      baseUrl: '',
      defaultModel: 'fun-music-v1',
      models: [{ value: 'fun-music-v1' }],
      hint: '邀测模型；业务空间需填写 Workspace 级 /api/v1 地址。',
    },
  ],
};

/** 按已存 Base URL 反查渠道；匹配不到时落到对应域的自定义渠道。 */
export function channelIdForBase(
  channels: readonly CloudChannel[] | undefined,
  baseUrl: string,
): string | undefined {
  if (channels === undefined || channels.length === 0) return undefined;
  const exact = channels.find((channel) => channel.baseUrl === baseUrl.trim());
  if (exact !== undefined) return exact.id;
  if (isBailianNativeUrl(baseUrl)) {
    return channels.find((channel) => channel.id.includes('bailian'))?.id ?? channels[0]?.id;
  }
  return channels.find((channel) => channel.id.endsWith('custom'))?.id ?? channels[0]?.id;
}
