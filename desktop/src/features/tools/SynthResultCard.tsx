/** 文字转语音的本次合成结果：播放、在文件夹中定位；不提供尚无后端能力的“另存为”。 */
import { FolderOpenOutlined } from '@ant-design/icons';
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { mediaUrl, revealInFolder } from '../../services/client';
import { tokens } from '../../styles/theme';
import { baseNameOf } from './toolShared';

export interface SynthResult {
  readonly path: string;
  readonly engine: string;
  readonly chars: number;
  readonly voiceName: string;
}

function Kv({ label, value }: { readonly label: string; readonly value: string }): ReactElement {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: tokens.spaceMd, fontSize: tokens.text.meta.size }}>
      <span style={{ color: tokens.textTertiary }}>{label}</span>
      <b
        style={{
          color: tokens.textSecondary,
          fontWeight: 600,
          fontFamily: tokens.fontFamilyMono,
          textAlign: 'right',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {value}
      </b>
    </div>
  );
}

export function SynthResultCard({ result }: { readonly result: SynthResult }): ReactElement {
  const { message } = AntdApp.useApp();

  const play = (): void => {
    new Audio(mediaUrl(result.path)).play().catch(() => message.warning('播放失败'));
  };

  const reveal = (): void => {
    void revealInFolder(result.path).then((r) => {
      if (!r.ok) message.warning(r.reason);
    });
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      <div
        style={{
          border: `1px solid ${tokens.borderSecondary}`,
          background: tokens.bgInput,
          borderRadius: tokens.radiusControl,
          padding: tokens.spaceMd,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 11 }}>
          <button
            type="button"
            aria-label="播放合成音频"
            onClick={play}
            style={{
              width: 40,
              height: 40,
              flex: 'none',
              borderRadius: tokens.radiusChip,
              border: 0,
              display: 'grid',
              placeItems: 'center',
              background: tokens.colorPrimary,
              color: tokens.bgInput,
              cursor: 'pointer',
              fontSize: tokens.text.sectionTitle.size,
            }}
          >
            ▶
          </button>
          <div style={{ minWidth: 0 }}>
            <div
              style={{
                fontSize: tokens.text.meta.size,
                fontWeight: 600,
                color: tokens.textPrimary,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {baseNameOf(result.path)}
            </div>
            <div style={{ marginTop: 2, fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
              {`${String(result.chars)} 字 · ${result.engine}`}
            </div>
          </div>
        </div>
      </div>

      <Kv label="音色" value={result.voiceName} />
      <Kv label="引擎" value={result.engine} />
      <Kv label="字数" value={String(result.chars)} />

      <div style={{ display: 'flex', gap: tokens.spaceSm }}>
        <Button size="small" icon={<FolderOpenOutlined />} onClick={reveal}>
          打开所在位置
        </Button>
      </div>
    </div>
  );
}
