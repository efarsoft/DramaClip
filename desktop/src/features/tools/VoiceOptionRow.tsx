/** 单个音色选项行：整行可选中，试听为独立按钮且错误按行隔离，避免嵌套交互元素。 */
import { SoundOutlined } from '@ant-design/icons';
import { App as AntdApp, Spin } from 'antd';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { mediaUrl, ttsApi } from '../../services/client';
import { tokens } from '../../styles/theme';

export interface VoiceOption {
  readonly id: string;
  readonly name: string;
  readonly badge: string;
  readonly sub: string;
}

function VoiceLabels({ name, badge, sub }: { readonly name: string; readonly badge: string; readonly sub: string }): ReactElement {
  return (
    <span style={{ minWidth: 0, flex: 1 }}>
      <span
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          fontSize: tokens.text.meta.size,
          fontWeight: 600,
          color: tokens.textPrimary,
        }}
      >
        <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{name}</span>
        <span
          style={{
            flex: 'none',
            fontSize: tokens.text.badge.size,
            color: tokens.textTertiary,
            border: `1px solid ${tokens.borderSecondary}`,
            borderRadius: tokens.radiusChip,
            padding: '1px 7px',
            fontWeight: 500,
          }}
        >
          {badge}
        </span>
      </span>
      <span
        style={{
          display: 'block',
          marginTop: 2,
          fontSize: tokens.text.badge.size,
          color: tokens.textTertiary,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
      >
        {sub}
      </span>
    </span>
  );
}

function PreviewButton({
  name,
  busy,
  failed,
  onPreview,
}: {
  readonly name: string;
  readonly busy: boolean;
  readonly failed: boolean;
  readonly onPreview: (event: React.MouseEvent) => void;
}): ReactElement {
  return (
    <button
      type="button"
      aria-label={`试听 ${name}`}
      onClick={onPreview}
      style={{
        width: 30,
        height: 30,
        flex: 'none',
        display: 'grid',
        placeItems: 'center',
        borderRadius: tokens.radiusThumb,
        border: `1px solid ${tokens.borderSecondary}`,
        color: failed ? tokens.colorError : tokens.textSecondary,
        background: tokens.bgElevated,
        cursor: 'pointer',
      }}
    >
      {busy ? <Spin size="small" /> : <SoundOutlined />}
    </button>
  );
}

export function VoiceOptionRow({
  option,
  selected,
  onSelect,
}: {
  readonly option: VoiceOption;
  readonly selected: boolean;
  readonly onSelect: (id: string) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const preview = (event: React.MouseEvent): void => {
    event.stopPropagation();
    if (busy) return;
    setBusy(true);
    setFailed(false);
    void ttsApi
      .preview('', '', option.id)
      .then((result) => {
        new Audio(mediaUrl(result.path)).play().catch(() => {
          message.warning('播放失败');
        });
      })
      .catch((error: unknown) => {
        setFailed(true);
        message.error(error instanceof Error ? error.message : '试听失败');
      })
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <div>
      <div
        role="radio"
        aria-checked={selected}
        tabIndex={0}
        onClick={() => { onSelect(option.id); }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            onSelect(option.id);
          }
        }}
        style={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          gap: 11,
          padding: '10px 12px',
          textAlign: 'left',
          borderRadius: tokens.radiusControl,
          border: `1px solid ${selected ? tokens.colorPrimary : tokens.borderSecondary}`,
          background: selected ? tokens.accentSoft : tokens.bgInput,
          cursor: 'pointer',
        }}
      >
        <span
          style={{
            width: 15,
            height: 15,
            borderRadius: tokens.radiusChip,
            flex: 'none',
            border: `2px solid ${selected ? tokens.colorPrimary : tokens.borderSecondary}`,
            position: 'relative',
          }}
        >
          {selected && (
            <span
              style={{
                position: 'absolute',
                inset: 3,
                borderRadius: tokens.radiusChip,
                background: tokens.colorPrimary,
              }}
            />
          )}
        </span>
        <VoiceLabels name={option.name} badge={option.badge} sub={option.sub} />
        <PreviewButton name={option.name} busy={busy} failed={failed} onPreview={preview} />
      </div>
      {failed && (
        <span
          style={{
            display: 'block',
            marginTop: 4,
            paddingLeft: 26,
            fontSize: tokens.text.badge.size,
            color: tokens.colorError,
          }}
        >
          试听失败，可稍后重试或到资源库检查该音色。
        </span>
      )}
    </div>
  );
}
