/** 一张音色卡（规格 05 §1）：试听块 + 名字 + 来源行 + 徽章 + 三个动作。
 *
 *  唯一 primary 是「设为旁白」；不可点时**仍然可点**——点了给出原因与下一步
 *  （去下载模型 / 先打开一部剧），不是灰色死按钮。
 */
import { DeleteOutlined, EditOutlined, SoundOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Tooltip } from 'antd';
import type { ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { badgeOf, metaLine, setVoiceBlocked } from './voiceLibrary';
import { RenameModal } from './RenameModal';

const TONE_COLOR: Record<string, string> = {
  success: tokens.colorSuccess,
  info: tokens.colorInfo,
  warning: tokens.colorWarning,
  error: tokens.colorError,
};

const TONE_SOFT: Record<string, string> = {
  success: tokens.successSoft,
  info: tokens.accentSoft,
  warning: tokens.warningSoft,
  error: tokens.errorSoft,
};

const NOTE = { fontSize: tokens.text.badge.size, color: tokens.textTertiary } as const;

export function VoiceCard({
  profile,
  engine,
  projectId,
  busy,
  failed,
  renaming,
  onPreview,
  onSetVoice,
  onRename,
  onArchive,
  onOpenRename,
}: {
  profile: VoiceProfileView;
  engine: string;
  projectId: string | null;
  busy: string;
  failed: string;
  renaming: boolean;
  onPreview: (profile: VoiceProfileView) => void;
  onSetVoice: (profile: VoiceProfileView) => void;
  onRename: (profile: VoiceProfileView, name: string) => void;
  onArchive: (profileId: string) => void;
  onOpenRename: (profileId: string | null) => void;
}): ReactElement {
  const badge = badgeOf(profile);
  const blocked = setVoiceBlocked(profile, { engine, projectId });
  const mine = busy === profile.id;

  return (
    <div
      data-testid={`voice-card-${profile.id}`}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceSm,
        minWidth: 320,
        flex: '1 1 320px',
        padding: tokens.spaceMd,
        background: tokens.bgElevated,
        border: `1px solid ${tokens.border}`,
        borderRadius: tokens.radiusCard,
      }}
    >
      <Head
        profile={profile}
        busy={mine}
        onPreview={onPreview}
        onArchive={onArchive}
        onOpenRename={onOpenRename}
      />
      <span style={NOTE}>{metaLine(profile)}</span>
      {profile.origin_note !== '' && (
        <Tooltip title="来源与许可是内置卡的凭据：这张卡的声音来自模型自带音色，换机器不会变">
          <span style={NOTE} data-testid={`voice-origin-${profile.id}`}>
            {profile.origin_note}
          </span>
        </Tooltip>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <Tooltip title={badge.why}>
          <span
            style={{
              fontSize: tokens.text.badge.size,
              color: TONE_COLOR[badge.tone],
              background: TONE_SOFT[badge.tone],
              padding: `${tokens.spaceXs} ${tokens.spaceSm}`,
              borderRadius: tokens.radiusChip,
            }}
          >
            {badge.label}
          </span>
        </Tooltip>
        <span style={{ flex: 1 }} />
        <Button
          size="small"
          type="primary"
          disabled={profile.archived_at !== null || busy !== ''}
          title={blocked}
          onClick={() => {
            onSetVoice(profile);
          }}
        >
          设为旁白
        </Button>
      </div>
      {blocked !== '' && <span style={NOTE}>{blocked}</span>}
      {failed !== '' && (
        <span style={{ ...NOTE, color: tokens.colorError }}>{failed}</span>
      )}
      <RenameModal
        open={renaming}
        name={profile.name}
        onClose={() => {
          onOpenRename(null);
        }}
        onSubmit={(name) => {
          onOpenRename(null);
          onRename(profile, name);
        }}
      />
    </div>
  );
}

function Head({
  profile,
  busy,
  onPreview,
  onArchive,
  onOpenRename,
}: {
  profile: VoiceProfileView;
  busy: boolean;
  onPreview: (profile: VoiceProfileView) => void;
  onArchive: (profileId: string) => void;
  onOpenRename: (profileId: string | null) => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
      <Button
        size="small"
        shape="square"
        icon={<SoundOutlined />}
        loading={busy}
        aria-label={`试听 ${profile.name}`}
        onClick={() => {
          onPreview(profile);
        }}
        style={{ width: 40, height: 40, background: tokens.accentSoft, border: 'none' }}
      />
      <span style={{ flex: 1, minWidth: 0, fontSize: tokens.text.body.size, color: tokens.textPrimary }}>
        {profile.name}
      </span>
      <Button
        type="text"
        size="small"
        icon={<EditOutlined />}
        aria-label="改名"
        onClick={() => {
          onOpenRename(profile.id);
        }}
      />
      <ArchiveButton profile={profile} onArchive={onArchive} />
    </div>
  );
}

function ArchiveButton({
  profile,
  onArchive,
}: {
  profile: VoiceProfileView;
  onArchive: (profileId: string) => void;
}): ReactElement {
  return (
    <Popconfirm
      title="归档这张音色？"
      description={
        profile.referenced_by > 0
          ? `还有 ${String(profile.referenced_by)} 个项目绑着它：归档后那些项目出片会提示「音色已归档」`
          : '归档后不再出现在列表里，已有项目不受影响'
      }
      okText="归档"
      cancelText="算了"
      onConfirm={() => {
        onArchive(profile.id);
      }}
    >
      <Button type="text" size="small" icon={<DeleteOutlined />} aria-label="归档" />
    </Popconfirm>
  );
}
