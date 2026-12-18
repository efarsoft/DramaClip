/** 一张音色卡：试听块 + 名字 + 来源行 + 徽章 + 动作。
 *
 *  主操作随剧集上下文变化：
 *  - 已打开剧：可用卡可「设为旁白」，当前绑定卡显示「当前旁白」；
 *  - 未打开剧：按钮是「选用到剧集」，点击先选剧再绑定（而不是整排禁用 + 重复提示）。
 *  单卡试听/合成错误只通过 `error` 显示在本卡内，不由父级广播。
 */
import { CheckOutlined, DeleteOutlined, EditOutlined, InfoCircleOutlined, SoundOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Tooltip } from 'antd';
import type { ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { tokens } from '../../styles/theme';
import { badgeOf, metaLine, setVoiceBlocked } from './voiceLibrary';
import { RenameModal } from './RenameModal';

const NOTE = { fontSize: tokens.text.badge.size, color: tokens.textTertiary } as const;

export function VoiceCard({
  profile,
  engine,
  projectId,
  busy,
  error,
  bound,
  renaming,
  onPreview,
  onSetVoice,
  onPickProject,
  onRename,
  onArchive,
  onOpenRename,
}: {
  profile: VoiceProfileView;
  engine: string;
  projectId: string | null;
  /** 全局动作忙锁（任一动作进行中时禁用主按钮，避免并发建卡/绑定）。 */
  busy: string;
  /** 仅属于这张卡的错误（试听/合成）；空串=无。 */
  error: string;
  /** 是否为当前剧集显式绑定的旁白。 */
  bound: boolean;
  renaming: boolean;
  onPreview: (profile: VoiceProfileView) => void;
  onSetVoice: (profile: VoiceProfileView) => void;
  onPickProject: (profile: VoiceProfileView) => void;
  onRename: (profile: VoiceProfileView, name: string) => void;
  onArchive: (profileId: string) => void;
  onOpenRename: (profileId: string | null) => void;
}): ReactElement {
  const badge = badgeOf(profile);
  // 缺剧集不算卡的问题：无剧时改走选剧流程，不在每张卡重复「先打开一部剧」。
  const blocked = projectId === null ? '' : setVoiceBlocked(profile, { engine, projectId });
  const mine = busy === profile.id;

  return (
    <div
      data-testid={`voice-card-${profile.id}`}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceSm,
        minWidth: 300,
        flex: '1 1 300px',
        padding: tokens.spaceMd,
        background: bound ? tokens.accentSoft : tokens.bgElevated,
        border: `1px solid ${bound ? tokens.colorPrimary : tokens.border}`,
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
        <Tooltip title={`来源与许可：${profile.origin_note}`}>
          <span
            data-testid={`voice-origin-${profile.id}`}
            style={{
              ...NOTE,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              cursor: 'help',
            }}
          >
            <InfoCircleOutlined style={{ flex: 'none' }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{profile.origin_note}</span>
          </span>
        </Tooltip>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <StatusChip tone={badge.tone} hint={badge.why}>
          {badge.label}
        </StatusChip>
        <span style={{ flex: 1 }} />
        <MainAction
          profile={profile}
          projectId={projectId}
          busy={busy !== ''}
          bound={bound}
          blocked={blocked}
          onSetVoice={onSetVoice}
          onPickProject={onPickProject}
        />
      </div>
      {blocked !== '' && <span style={NOTE}>{blocked}</span>}
      {error !== '' && (
        <span
          data-testid={`voice-error-${profile.id}`}
          style={{ ...NOTE, color: tokens.colorError, wordBreak: 'break-word' }}
        >
          {error}
        </span>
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

function MainAction({
  profile,
  projectId,
  busy,
  bound,
  blocked,
  onSetVoice,
  onPickProject,
}: {
  profile: VoiceProfileView;
  projectId: string | null;
  busy: boolean;
  bound: boolean;
  blocked: string;
  onSetVoice: (profile: VoiceProfileView) => void;
  onPickProject: (profile: VoiceProfileView) => void;
}): ReactElement {
  if (bound && projectId !== null) {
    return (
      <Button
        size="small"
        disabled
        icon={<CheckOutlined />}
        style={{
          background: tokens.successSoft,
          borderColor: 'transparent',
          color: tokens.colorSuccess,
          fontWeight: 600,
        }}
      >
        当前旁白
      </Button>
    );
  }
  if (projectId === null) {
    return (
      <Button
        size="small"
        type="primary"
        disabled={profile.archived_at !== null || busy}
        onClick={() => {
          onPickProject(profile);
        }}
      >
        选用到剧集
      </Button>
    );
  }
  return (
    <Button
      size="small"
      type="primary"
      disabled={profile.archived_at !== null || busy}
      title={blocked}
      onClick={() => {
        onSetVoice(profile);
      }}
    >
      设为旁白
    </Button>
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
