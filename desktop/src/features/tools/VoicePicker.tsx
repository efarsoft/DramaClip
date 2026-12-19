/** 工具箱配音音色选择：引擎默认 + 资源库可用音色卡；每行试听与错误隔离在 VoiceOptionRow。 */
import { Spin } from 'antd';
import type { VoiceProfileView } from '@dramaclip/protocol';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { engineLabel, humanizeSourceNote } from '../voices/voiceLibrary';
import { VoiceOptionRow, type VoiceOption } from './VoiceOptionRow';

const DEFAULT_ID = '';

export function VoicePicker({
  voices,
  loading,
  profileId,
  onSelect,
}: {
  readonly voices: readonly VoiceProfileView[];
  readonly loading: boolean;
  readonly profileId: string;
  readonly onSelect: (id: string) => void;
}): ReactElement {
  if (loading) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, color: tokens.textTertiary }}>
        <Spin size="small" />
        <span style={{ fontSize: tokens.text.meta.size }}>加载音色库…</span>
      </div>
    );
  }

  const options: VoiceOption[] = [
    { id: DEFAULT_ID, name: '引擎默认音色', badge: '默认', sub: '使用当前配音引擎与设置中的默认声音' },
    ...voices
      .filter((voice) => voice.usable && voice.archived_at === null)
      .map((voice) => ({
        id: voice.id,
        name: voice.name,
        badge: engineLabel(voice.engine),
        sub: humanizeSourceNote(voice.origin_note) || voice.lang,
      })),
  ];

  return (
    <div
      role="radiogroup"
      aria-label="配音音色"
      style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}
    >
      {options.map((option) => (
        <VoiceOptionRow
          key={option.id === DEFAULT_ID ? '__default__' : option.id}
          option={option}
          selected={profileId === option.id}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}
