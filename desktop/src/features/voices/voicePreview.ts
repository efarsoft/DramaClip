/** 试听一段音色卡：合成走 `tts.preview`（服务端同一个解析函数），出声在这里。
 *
 *  模块级只留一个播放器实例：连点两张卡时上一段必须停掉，两段叠着放听不出差别。
 */
import type { VoiceProfileView } from '@dramaclip/protocol';
import { mediaUrl, ttsApi } from '../../services/client';

let current: HTMLAudioElement | null = null;

export async function playProfilePreview(profile: VoiceProfileView): Promise<void> {
  const result = await ttsApi.preview(profile.engine, '', profile.id);
  current?.pause();
  const element = new Audio(mediaUrl(result.path));
  current = element;
  void Promise.resolve(element.play()).catch(() => undefined);
}
