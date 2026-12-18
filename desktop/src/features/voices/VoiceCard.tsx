/** 声音库的一行：圆形试听钮 + 名称/来源副标题 + 状态徽章 + 主动作与整理操作。
 *
 *  资源库按原型用「分组容器 + 列表行」，而不是卡片网格：同一屏能扫过更多嗓子，
 *  技术标识（模型包、引擎家族、许可长串）不占主行，收进末尾的来源信息提示。
 *
 *  主操作随剧集上下文变化：
 *  - 已打开剧：可用行可「设为旁白」，当前绑定行显示绿色禁用的「当前旁白」；
 *  - 未打开剧：按钮是「选用到剧集」，点击先选剧再绑定（而不是整排禁用 + 重复提示）。
 *  单行试听/合成错误只通过 `error` 显示在本行内，不由父级广播。
 */
import {
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  InfoCircleOutlined,
  SoundOutlined,
} from '@ant-design/icons';
import { Button, Popconfirm, Tooltip } from 'antd';
import type { ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { tokens } from '../../styles/theme';
import { badgeOf, metaLine, setVoiceBlocked } from './voiceLibrary';
import { RenameModal } from './RenameModal';

const SUB = { fontSize: tokens.text.badge.size, color: tokens.textTertiary } as const;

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
  /** 仅属于这一行的错误（试听/合成）；空串=无。 */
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
  // 缺剧集不算这张卡的问题：无剧时改走选剧流程，不在每行重复「先打开一部剧」。
  const blocked = projectId === null ? '' : setVoiceBlocked(profile, { engine, projectId });
  // 质检/归档原因已经由状态徽章表达，副标题下只补徽章没说的「引擎会被切换」这类提示。
  const hint = badge.label === '可用' ? blocked : '';
  const mine = busy === profile.id;

  return (
    <div
      data-testid={`voice-card-${profile.id}`}
      style={{
        display: 'grid',
        gridTemplateColumns: '38px minmax(0, 1fr) auto auto',
        alignItems: 'center',
        gap: tokens.spaceMd,
        padding: '10px 16px',
        background: bound ? tokens.accentSoft : 'transparent',
        boxShadow: bound ? `inset 3px 0 0 ${tokens.colorPrimary}` : 'inset 3px 0 0 transparent',
      }}
    >
      <Button
        shape="circle"
        icon={<SoundOutlined />}
        loading={mine}
        aria-label={`试听 ${profile.name}`}
        onClick={() => {
          onPreview(profile);
        }}
        style={{
          width: 38,
          height: 38,
          flex: 'none',
          background: bound ? tokens.checkedSoft : tokens.bgInput,
          border: `1px solid ${bound ? tokens.colorPrimary : tokens.borderSecondary}`,
          color: bound ? tokens.colorPrimary : tokens.textSecondary,
        }}
      />

      <VoiceText profile={profile} bound={bound} hint={hint} error={error} />

      <StatusChip tone={badge.tone} hint={badge.why}>
        {badge.label}
      </StatusChip>

      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flex: 'none' }}>
        <MainAction
          profile={profile}
          projectId={projectId}
          busy={busy !== ''}
          bound={bound}
          blocked={blocked}
          onSetVoice={onSetVoice}
          onPickProject={onPickProject}
        />
        <IconButton
          label="改名"
          onClick={() => {
            onOpenRename(profile.id);
          }}
        >
          <EditOutlined />
        </IconButton>
        <ArchiveButton profile={profile} onArchive={onArchive} />
        {profile.origin_note !== '' && (
          <Tooltip title={`来源与许可：${profile.origin_note}`}>
            <span
              data-testid={`voice-origin-${profile.id}`}
              data-origin={profile.origin_note}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 28,
                height: 28,
                color: tokens.textTertiary,
                cursor: 'help',
              }}
            >
              <InfoCircleOutlined />
            </span>
          </Tooltip>
        )}
      </div>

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

function VoiceText({
  profile,
  bound,
  hint,
  error,
}: {
  profile: VoiceProfileView;
  bound: boolean;
  hint: string;
  error: string;
}): ReactElement {
  return (
    <div style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
      <span
        style={{
          fontSize: tokens.text.body.size,
          fontWeight: bound ? 600 : 500,
          color: tokens.textPrimary,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {profile.name}
      </span>
      <span style={SUB}>{metaLine(profile)}</span>
      {hint !== '' && <span style={{ ...SUB, color: tokens.colorWarning }}>{hint}</span>}
      {error !== '' && (
        <span
          data-testid={`voice-error-${profile.id}`}
          style={{ ...SUB, color: tokens.colorError, wordBreak: 'break-word' }}
        >
          {error}
        </span>
      )}
    </div>
  );
}

function IconButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: ReactElement;
}): ReactElement {
  return (
    <Button
      type="text"
      size="small"
      aria-label={label}
      onClick={onClick}
      style={{ color: tokens.textTertiary }}
    >
      {children}
    </Button>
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
      <Button
        type="text"
        size="small"
        icon={<DeleteOutlined />}
        aria-label="归档"
        style={{ color: tokens.textTertiary }}
      />
    </Popconfirm>
  );
}
