import type { BgmEmotion } from '@dramaclip/protocol';

/** BGM 资产与生成面板共用的情绪词典；顺序就是曲库页签顺序。 */
export const BGM_EMOTIONS: readonly { key: BgmEmotion; label: string }[] = [
  { key: 'default', label: '默认' },
  { key: 'anger', label: '愤怒' },
  { key: 'triumph', label: '胜利' },
  { key: 'suspense', label: '悬疑' },
  { key: 'sadness', label: '悲情' },
];
