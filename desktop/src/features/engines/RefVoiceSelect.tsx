/** IndexTTS 的音色=参考音频：文件选择代替下拉（零样本克隆任意人声）。 */
import { Button } from 'antd';
import type { ReactElement } from 'react';
import { pickAudioFile } from '../../services/client';
import { tokens } from '../../styles/theme';
import type { DomainTabProps } from './EnginesPage';
import { voiceSettingKey, voiceSlotKey } from './ttsVoices';

const DEFAULT_HINT = '未选择——合成需要一段 3~10 秒人声';
const SLOT_HINT: Record<'a' | 'b', string> = {
  a: '未选择——对谈里 A 角会跟 B 角同色',
  b: '未选择——对谈里 B 角会跟 A 角同色',
};

/** `slot` 给了就写 `tts.voice.indextts2.a/.b`：双人对谈两个角色各一条参考音。 */
export function RefVoiceSelect({
  settings,
  onSave,
  slot,
  engine = 'indextts2',
}: {
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
  slot?: 'a' | 'b';
  engine?: string;
}): ReactElement {
  const key =
    slot === undefined ? voiceSettingKey(engine) : voiceSlotKey(engine, slot);
  const value = settings[key] ?? '';
  const empty = value === '';
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm }}>
      <Button
        size="small"
        onClick={() => {
          void pickAudioFile().then((path) => {
            if (path !== null) onSave({ [key]: path });
          });
        }}
      >
        {empty ? '选择参考音频' : '更换参考音频'}
      </Button>
      <span
        style={{
          maxWidth: 220,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: empty ? tokens.colorWarning : tokens.textTertiary,
        }}
        title={value}
      >
        {empty ? (slot === undefined ? DEFAULT_HINT : SLOT_HINT[slot]) : value}
      </span>
    </span>
  );
}
