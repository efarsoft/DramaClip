/** 云端引擎启用前统一告知：外发类别、服务商、计费、关闭方式与本地替代。 */
import { Alert } from 'antd';
import type { ReactElement } from 'react';

const NOTICES: Readonly<Record<string, string>> = {
  llm:
    '启用后，编剧、分析与改写所需的台词摘录、提示词和生成文本会发送至所选服务商，按服务商 token 计费。'
    + '切回本地端点或停用该配置即可关闭外发；本地替代为 Ollama / LM Studio。',
  asr_cloud:
    '启用后，本地音频切片会上传至所选服务商；原始视频、项目名和源文件路径不会上传，按音频时长计费。'
    + '切回本地模型或停用该配置即可关闭外发；本地替代为 Whisper / Paraformer / SenseVoice。',
  tts_cloud:
    '启用后，待合成文本与音色或克隆参考音频会上传至所选服务商，按字符或音频时长计费。'
    + '切回本地引擎或停用该配置即可关闭外发；也可改用本地配音（预置音色 / 克隆模型）。',
  image:
    '启用后，每集均匀采样的画面帧会上传至所选服务商，按 token 计费。'
    + '切回本地 Qwen3-VL、关闭视觉轨或停用该配置即可关闭外发；也可改用 Qwen3-VL 本地画面理解。',
  image_gen:
    '启用后，成片参考帧会上传至所选服务商，按生成张数计费。停用该配置即可关闭外发；'
    + '关闭时默认封面仍为真实帧 + 标题字层，AI 候选需人工确认后选用。',
  music_cloud:
    '启用后，风格描述与纯器乐开关会上传至所选服务商，按生成时长计费。'
    + '切回本地 ACE-Step 或停用该配置即可关闭外发；本地替代为 ACE-Step 本地生成。',
};

export function CloudDataNotice({ domain }: { domain: string }): ReactElement {
  return (
    <Alert
      type="info"
      showIcon
      title="云端外发与计费"
      description={NOTICES[domain] ?? '启用云端服务后，相应内容会发送至所选服务商；请按服务商条款确认计费与数据边界。'}
    />
  );
}
