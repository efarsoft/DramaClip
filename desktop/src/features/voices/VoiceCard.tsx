/** 声音库的一行（对照资源库高保真原型的高密度列表行）。
 *
 *  七列：圆形试听钮 / 名称+副标题 / 装饰波形 / 状态徽章 / 双行来源 / 主操作 / 详情。
 *  改名、归档、许可与技术标识收进 `VoiceDetailDrawer`，主行只留最高频的绑定动作。
 *  单行试听错误与引擎切换提示以跨列内联条显示，不由父级广播。
 */
import { CheckOutlined, InfoCircleOutlined, SoundOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import { useState, type ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { tokens } from '../../styles/theme';
import { badgeOf, descLine, setVoiceBlocked, sourceLines, waveBars } from './voiceLibrary';

const SUB = { fontSize: tokens.text.badge.size, color: tokens.textTertiary, whiteSpace: 'nowrap' } as const;

export function VoiceCard({
  profile,
  engine,
  projectId,
  busy,
  error,
  bound,
  onPreview,
  onSetVoice,
  onPickProject,
  onDetail,
}: {
  profile: VoiceProfileView;
  engine: string;
  projectId: string | null;
  busy: string;
  error: string;
  bound: boolean;
  onPreview: (profile: VoiceProfileView) => void;
  onSetVoice: (profile: VoiceProfileView) => void;
  onPickProject: (profile: VoiceProfileView) => void;
  onDetail: (profile: VoiceProfileView) => void;
}): ReactElement {
  const [hover, setHover] = useState(false);
  const badge = badgeOf(profile);
  const blocked = projectId === null ? '' : setVoiceBlocked(profile, { engine, projectId });
  // 质检/归档原因已由徽章与详情抽屉承载，行内只额外提示「会切换配音引擎」与试听错误。
  const hint = badge.label === '可用' ? blocked : '';
  const mine = busy === profile.id;
  const source = sourceLines(profile);

  return (
    <div
      data-testid={`voice-card-${profile.id}`}
      onMouseEnter={() => { setHover(true); }}
      onMouseLeave={() => { setHover(false); }}
      style={{
        display: 'grid',
        gridTemplateColumns: '40px minmax(180px,1.5fr) 120px 108px minmax(140px,1.1fr) auto 32px',
        gap: 14,
        alignItems: 'center',
        padding: '11px 16px',
        background: bound ? tokens.checkedSoft : hover ? 'rgba(255,255,255,.025)' : 'transparent',
        transition: 'background .12s',
      }}
    >
      <PlayButton name={profile.name} loading={mine} onClick={() => { onPreview(profile); }} />

      <div style={{ minWidth: 0 }}>
        <div
          style={{
            fontWeight: 600,
            fontSize: tokens.text.meta.size,
            color: tokens.textPrimary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {profile.name}
        </div>
        <div style={{ ...SUB, marginTop: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {descLine(profile)}
        </div>
      </div>

      <Wave seed={profile.id} active={mine} />

      <StatusChip tone={badge.tone} hint={badge.why}>
        {badge.label}
      </StatusChip>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0, fontSize: tokens.text.control.size }}>
        <span style={{ color: tokens.textSecondary, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {source.primary}
        </span>
        <span style={{ color: tokens.textTertiary, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {source.secondary}
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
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

      <Button
        type="text"
        size="small"
        aria-label="详情"
        onClick={() => { onDetail(profile); }}
        style={{ width: 30, height: 30, color: tokens.textTertiary }}
      >
        <InfoCircleOutlined />
      </Button>

      {hint !== '' && <InlineAlert tone="warning" text={hint} testid={`voice-hint-${profile.id}`} />}
      {error !== '' && <InlineAlert tone="error" text={error} testid={`voice-error-${profile.id}`} />}
    </div>
  );
}

function PlayButton({
  name,
  loading,
  onClick,
}: {
  name: string;
  loading: boolean;
  onClick: () => void;
}): ReactElement {
  return (
    <Button
      shape="circle"
      icon={<SoundOutlined />}
      loading={loading}
      aria-label={`试听 ${name}`}
      onClick={onClick}
      style={{
        width: 38,
        height: 38,
        flex: 'none',
        background: tokens.accentSoft,
        border: 'none',
        color: tokens.colorPrimary,
      }}
    />
  );
}

function Wave({ seed, active }: { seed: string; active: boolean }): ReactElement {
  const bars = waveBars(seed);
  return (
    <span aria-hidden="true" style={{ display: 'flex', alignItems: 'center', gap: 2.5, height: 30, opacity: 0.75 }}>
      {bars.map((height, index) => (
        <i
          key={index}
          style={{
            width: 3,
            borderRadius: tokens.radiusDot,
            height,
            display: 'block',
            background: active ? tokens.colorPrimary : tokens.textTertiary,
          }}
        />
      ))}
    </span>
  );
}

function InlineAlert({ tone, text, testid }: { tone: 'warning' | 'error'; text: string; testid: string }): ReactElement {
  const color = tone === 'error' ? tokens.colorError : tokens.colorWarning;
  const soft = tone === 'error' ? tokens.errorSoft : tokens.warningSoft;
  return (
    <div
      data-testid={testid}
      style={{
        gridColumn: '1 / -1',
        padding: '7px 12px',
        borderRadius: tokens.radiusControl,
        background: soft,
        color,
        fontSize: tokens.text.badge.size,
        wordBreak: 'break-word',
      }}
    >
      {text}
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
        onClick={() => { onPickProject(profile); }}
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
      onClick={() => { onSetVoice(profile); }}
    >
      用于本剧
    </Button>
  );
}
