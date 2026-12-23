/** 音色详情抽屉：主列表行只放高频操作，低频/技术信息收在这里。
 *
 *  内容全部来自列表已有的 `VoiceProfileView`（QC、来源许可、引用数、payload），
 *  不额外发请求；改名复用 `RenameModal`，归档沿用带引用后果说明的二次确认。
 */
import {
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  SoundOutlined,
} from '@ant-design/icons';
import { Alert, Button, Drawer, Popconfirm } from 'antd';
import { useState, type ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { RenameModal } from './RenameModal';
import {
  canonicalEngine,
  capabilityLabel,
  descLine,
  durationOf,
  humanizeSourceNote,
  modelSourceLabel,
  qcReason,
  sourceLines,
} from './voiceLibrary';

const LABEL: Record<string, string> = {
  good: '清晰',
  fair: '一般',
  poor: '较差',
};

export function VoiceDetailDrawer({
  profile,
  projectId,
  busy,
  bound,
  onClose,
  onPreview,
  onSetVoice,
  onPickProject,
  onArchive,
  onRename,
}: {
  profile: VoiceProfileView | null;
  projectId: string | null;
  busy: string;
  bound: boolean;
  onClose: () => void;
  onPreview: (profile: VoiceProfileView) => void;
  onSetVoice: (profile: VoiceProfileView) => void;
  onPickProject: (profile: VoiceProfileView) => void;
  onArchive: (profileId: string) => void;
  onRename: (profile: VoiceProfileView, name: string) => void;
}): ReactElement {
  const [renaming, setRenaming] = useState(false);
  const open = profile !== null;
  const source = profile === null ? null : sourceLines(profile);
  const reason = profile === null ? '' : qcReason(profile);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      size={420}
      destroyOnHidden
      title={null}
      styles={{ body: { padding: 0 }, header: { display: 'none' } }}
      footer={
        profile === null ? null : (
          <DrawerFooter
            profile={profile}
            projectId={projectId}
            busy={busy}
            bound={bound}
            onClose={onClose}
            onSetVoice={onSetVoice}
            onPickProject={onPickProject}
            onArchive={onArchive}
          />
        )
      }
    >
      {profile !== null && source !== null && (
        <div style={{ display: 'flex', flexDirection: 'column' }}>
          <DrawerHeader
            profile={profile}
            previewing={busy === profile.id}
            onPreview={onPreview}
            onRename={() => {
              setRenaming(true);
            }}
          />

          <div style={{ padding: '18px 20px', display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
            {!profile.usable && reason !== '' && (
              <Alert type="warning" showIcon title={reason} />
            )}
            {profile.volatile && (
              <Alert type="info" showIcon title="云端音色由供应商提供，可能下架或变化，成片前建议重新试听。" />
            )}

            <QcGrid profile={profile} />

            <Kv label="来源" value={`${source.primary} · ${source.secondary}`} />
            {profile.origin_note !== '' && (
              <Kv label="来源与许可" value={humanizeSourceNote(profile.origin_note)} />
            )}
            <Kv
              label="被项目引用"
              value={
                profile.referenced_by > 0
                  ? `${String(profile.referenced_by)} 个项目（归档后这些项目下次出片会提示音色已归档）`
                  : '暂未被项目绑定'
              }
            />
            <Kv
              label="技术标识"
              mono
              value={`engine=${canonicalEngine(profile.engine)} · payload=${profile.payload}`}
            />
          </div>

          <RenameModal
            open={renaming}
            name={profile.name}
            onClose={() => { setRenaming(false); }}
            onSubmit={(name) => {
              setRenaming(false);
              onRename(profile, name);
            }}
          />
        </div>
      )}
    </Drawer>
  );
}

function DrawerHeader({
  profile,
  previewing,
  onPreview,
  onRename,
}: {
  profile: VoiceProfileView;
  previewing: boolean;
  onPreview: (profile: VoiceProfileView) => void;
  onRename: () => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: tokens.spaceMd,
        padding: '18px 20px',
        borderBottom: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      <Button
        shape="circle"
        icon={<SoundOutlined />}
        loading={previewing}
        aria-label={`试听 ${profile.name}`}
        onClick={() => {
          onPreview(profile);
        }}
        style={{
          width: 42,
          height: 42,
          flex: 'none',
          background: tokens.accentSoft,
          border: 'none',
          color: tokens.colorPrimary,
        }}
      />
      <div style={{ flex: 1, minWidth: 0 }}>
        <h3
          style={{
            margin: 0,
            fontSize: tokens.text.cardTitle.size,
            lineHeight: tokens.text.cardTitle.leading,
            color: tokens.textPrimary,
          }}
        >
          {profile.name}
        </h3>
        <div style={{ marginTop: 2, fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
          {descLine(profile)}
        </div>
      </div>
      <Button
        type="text"
        size="small"
        aria-label="改名"
        icon={<EditOutlined />}
        onClick={onRename}
      />
    </div>
  );
}

function Kv({ label, value, mono = false }: { label: string; value: string; mono?: boolean }): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{label}</span>
      <span
        style={{
          fontSize: tokens.text.meta.size,
          color: mono ? tokens.textTertiary : tokens.textSecondary,
          fontFamily: mono ? 'Consolas, monospace' : undefined,
          wordBreak: 'break-all',
          lineHeight: 1.6,
        }}
      >
        {value}
      </span>
    </div>
  );
}

function QcGrid({ profile }: { profile: VoiceProfileView }): ReactElement {
  const seconds = durationOf(profile);
  const grade = typeof profile.qc.grade === 'string' ? LABEL[profile.qc.grade] ?? '' : '';
  const snr = typeof profile.qc.snr_db === 'number' ? `${profile.qc.snr_db.toFixed(1)} dB` : '—';
  const clip = typeof profile.qc.clip_ratio === 'number' ? profile.qc.clip_ratio.toFixed(4) : '—';
  const single =
    profile.qc.single_speaker === true ? '单人' : profile.qc.single_speaker === false ? '多人/未知' : '未测';
  const clone = profile.kind === 'reference';
  const items: { k: string; v: string; warn?: boolean }[] = clone
    ? [
        { k: '发声方式', v: capabilityLabel(profile) },
        { k: '样本时长', v: seconds === null ? '—' : `${seconds.toFixed(1)}s` },
        { k: '质检', v: profile.usable ? grade || '通过' : '待整理', warn: !profile.usable },
        { k: '信噪比', v: snr },
        { k: '削波比例', v: clip },
        { k: '说话人', v: single },
      ]
    : [
        { k: '发声方式', v: capabilityLabel(profile) },
        { k: '发声模型', v: modelSourceLabel(profile) },
        { k: '样本时长', v: seconds === null ? '—' : `${seconds.toFixed(1)}s` },
      ];
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 9 }}>
      {items.map((item) => (
        <div
          key={item.k}
          style={{
            background: tokens.bgInput,
            border: `1px solid ${tokens.borderSecondary}`,
            borderRadius: tokens.radiusControl,
            padding: '10px 12px',
          }}
        >
          <div style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{item.k}</div>
          <div
            style={{
              marginTop: 2,
              fontSize: tokens.text.metric.size,
              fontWeight: 600,
              color: item.warn ? tokens.colorWarning : tokens.textPrimary,
            }}
          >
            {item.v}
          </div>
        </div>
      ))}
    </div>
  );
}

function DrawerFooter({
  profile,
  projectId,
  busy,
  bound,
  onClose,
  onSetVoice,
  onPickProject,
  onArchive,
}: {
  profile: VoiceProfileView;
  projectId: string | null;
  busy: string;
  bound: boolean;
  onClose: () => void;
  onSetVoice: (profile: VoiceProfileView) => void;
  onPickProject: (profile: VoiceProfileView) => void;
  onArchive: (profileId: string) => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
      <Popconfirm
        title="归档这张音色？"
        description={
          profile.referenced_by > 0
            ? `还有 ${String(profile.referenced_by)} 个项目绑着它`
            : '归档后不再出现在列表，已有项目不受影响'
        }
        okText="归档"
        cancelText="取消"
        onConfirm={() => {
          onArchive(profile.id);
          onClose();
        }}
      >
        <Button danger type="text" icon={<DeleteOutlined />}>
          归档
        </Button>
      </Popconfirm>
      <span style={{ flex: 1 }} />
      {bound && projectId !== null ? (
        <Button disabled icon={<CheckOutlined />} style={{ background: tokens.successSoft, borderColor: 'transparent', color: tokens.colorSuccess, fontWeight: 600 }}>
          当前旁白
        </Button>
      ) : projectId === null ? (
        <Button
          type="primary"
          disabled={profile.archived_at !== null || busy !== ''}
          onClick={() => {
            onPickProject(profile);
            onClose();
          }}
        >
          选用到剧集
        </Button>
      ) : (
        <Button
          type="primary"
          disabled={profile.archived_at !== null || busy !== ''}
          onClick={() => {
            onSetVoice(profile);
            onClose();
          }}
        >
          用于本剧
        </Button>
      )}
    </div>
  );
}
