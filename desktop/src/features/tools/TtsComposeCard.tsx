/** 文字转语音的文案输入卡：来源标记、全文输入、字数与合成动作。 */
import { AudioOutlined, CloseOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import type { ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';

function SourceBadge({ name, onClear }: { readonly name: string; readonly onClear: () => void }): ReactElement {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 8,
        fontSize: tokens.text.badge.size,
        color: tokens.colorInfo,
        background: tokens.accentSoft,
        borderRadius: tokens.radiusChip,
        padding: '3px 8px 3px 12px',
      }}
    >
      {`来自：${name}`}
      <button
        type="button"
        aria-label="移除来源标记"
        onClick={onClear}
        style={{ border: 0, background: 'transparent', color: tokens.colorInfo, cursor: 'pointer', padding: 0 }}
      >
        <CloseOutlined />
      </button>
    </span>
  );
}

export function TtsComposeCard({
  draft,
  onDraft,
  sourceName,
  onClearSource,
  synthesizing,
  charCount,
  onSynthesize,
}: {
  readonly draft: string;
  readonly onDraft: (text: string) => void;
  readonly sourceName: string | null;
  readonly onClearSource: () => void;
  readonly synthesizing: boolean;
  readonly charCount: number;
  readonly onSynthesize: () => void;
}): ReactElement {
  return (
    <PageSection
      title="合成文案"
      extra={sourceName !== null ? <SourceBadge name={sourceName} onClear={onClearSource} /> : undefined}
    >
      <textarea
        rows={9}
        value={draft}
        placeholder="粘贴文案全文，或在「视频文案提取 / 语音转文字」结果里点「送配音」。长文由引擎自动分块逐段合成。"
        onChange={(event) => {
          onDraft(event.target.value);
        }}
        style={{
          width: '100%',
          resize: 'vertical',
          background: tokens.bgInput,
          border: `1px solid ${tokens.borderSecondary}`,
          borderRadius: tokens.radiusControl,
          color: tokens.textSecondary,
          padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
          fontSize: tokens.text.meta.size,
          lineHeight: 1.7,
          fontFamily: 'inherit',
        }}
      />
      <div
        style={{
          marginTop: tokens.spaceSm,
          display: 'flex',
          gap: tokens.spaceSm,
          alignItems: 'center',
          flexWrap: 'wrap',
        }}
      >
        <Button type="primary" icon={<AudioOutlined />} loading={synthesizing} onClick={onSynthesize}>
          合成语音
        </Button>
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          {synthesizing ? '合成中，长文自动分块逐段合成' : `${String(charCount)} 字`}
        </span>
      </div>
    </PageSection>
  );
}
