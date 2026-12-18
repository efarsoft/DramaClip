/** 成片快速详情抽屉：四项自检度量原文 + 扩展读数 + 来源/文件/发布状态 + 常用操作。
 *  完整发布录入、对账与 A/B 仍在 /works/:id 详情页，这里只做列表期的检视与跳转。 */
import { Button, Drawer, Tag, Tooltip } from 'antd';
import {
  CheckCircleFilled,
  CloseCircleFilled,
  MinusCircleFilled,
} from '@ant-design/icons';
import type { WorkItem } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';
import {
  durationLabel,
  episodeLabel,
  formatDate,
  formatWhen,
  publishCellState,
  selfCheckBadges,
  selfCheckReadings,
  splitAngle,
  type SelfCheckBadge,
} from './worksView';

export interface WorkDetailDrawerProps {
  work: WorkItem | null;
  onClose: () => void;
  onPreview: (work: WorkItem) => void;
  onFolder: (work: WorkItem) => void;
  onJumpPlan: (work: WorkItem) => void;
  onOpenFull: (work: WorkItem) => void;
}

export function WorkDetailDrawer(props: WorkDetailDrawerProps): React.ReactElement {
  const { work, onClose } = props;
  return (
    <Drawer
      open={work !== null}
      onClose={onClose}
      size={420}
      destroyOnHidden
      title={work ? <DrawerTitle work={work} /> : undefined}
      footer={work ? <DrawerFooter {...props} work={work} /> : undefined}
    >
      {work ? <DrawerBody work={work} /> : null}
    </Drawer>
  );
}

function DrawerTitle({ work }: { work: WorkItem }): React.ReactElement {
  const modeText = modeLabel(work.narration_mode);
  const angleLabel = splitAngle(work.angle, modeText);
  return (
    <div style={{ minWidth: 0 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        {angleLabel.tag ? <Tag color="gold" style={{ marginInlineEnd: 0 }}>{angleLabel.tag}</Tag> : null}
        <span
          style={{
            color: tokens.textPrimary,
            fontSize: tokens.text.cardTitle.size,
            fontWeight: tokens.text.cardTitle.weight,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {angleLabel.title}
        </span>
      </div>
      <div style={{ marginTop: 4, fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
        {`${work.project_name} · ${modeLabel(work.narration_mode)} · ${episodeLabel(work.episode_ids) || '未记录取材'} · ${formatWhen(work.completed_at)}`}
      </div>
    </div>
  );
}

function DrawerBody({ work }: { work: WorkItem }): React.ReactElement {
  const badges = selfCheckBadges(work.selfcheck);
  const readings = selfCheckReadings(work.selfcheck);
  const publishState = publishCellState(work, Date.now());
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      <section>
        <SectionLabel>自检结果（度量原文）</SectionLabel>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {badges.map((badge) => <CheckRow key={badge.key} badge={badge} />)}
          {readings.map((row) => (
            <div
              key={row.key}
              style={{
                border: `1px solid ${tokens.borderSecondary}`,
                borderRadius: tokens.radiusControl,
                padding: '8px 12px',
                background: tokens.bgInput,
              }}
            >
              <div style={{ fontSize: tokens.text.meta.size, fontWeight: tokens.text.body.weightActive, color: toneColor(row.tone) }}>
                {row.text}
              </div>
              <div style={{ marginTop: 2, fontSize: tokens.text.badge.size, lineHeight: 1.6, color: tokens.textTertiary }}>
                {row.detail}
              </div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <SectionLabel>来源与文件</SectionLabel>
        <dl style={{ display: 'grid', gridTemplateColumns: '64px 1fr', gap: '8px 12px', margin: 0 }}>
          <MetaKey>取材</MetaKey>
          <MetaValue>{`${modeLabel(work.narration_mode)} · ${episodeLabel(work.episode_ids) || '未记录集数'} · 完成于 ${formatWhen(work.completed_at)}`}</MetaValue>
          <MetaKey>时长</MetaKey>
          <MetaValue>{durationLabel(work.duration_s) || '—'}</MetaValue>
          <MetaKey>文件</MetaKey>
          <MetaValue mono breakAll>{work.output_path}</MetaValue>
        </dl>
      </section>

      <section>
        <SectionLabel>发布数据</SectionLabel>
        {work.publish_data ? (
          <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary, lineHeight: 1.8 }}>
            <div>{`平台：${work.publish_data.platform || '未填'}`}</div>
            <div>{`播放：${String(work.publish_data.plays)} · 完播率：${typeof work.publish_data.retention_pct === 'number' ? `${String(Math.round(work.publish_data.retention_pct))}%` : '—'}`}</div>
            <div style={{ color: tokens.textTertiary }}>{`录入于 ${formatDate(work.publish_data.recorded_at)}`}</div>
          </div>
        ) : (
          <div style={{ fontSize: tokens.text.meta.size, color: publishState === 'due' ? tokens.colorInfo : tokens.textTertiary }}>
            {publishState === 'due' ? '已超 72 小时未回填发布数据。' : '尚未回填发布数据。'}
            {'完整发布录入在详情页完成。'}
          </div>
        )}
      </section>
    </div>
  );
}

function CheckRow({ badge }: { badge: SelfCheckBadge }): React.ReactElement {
  const color = toneColor(badge.tone);
  const Icon = badge.tone === 'ok' ? CheckCircleFilled : badge.tone === 'fail' ? CloseCircleFilled : MinusCircleFilled;
  return (
    <div
      style={{
        display: 'flex',
        gap: 10,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusControl,
        padding: '9px 12px',
        background: tokens.bgInput,
      }}
    >
      <Icon style={{ color, fontSize: tokens.glyph.iconMd, marginTop: 2, flexShrink: 0 }} />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: tokens.text.meta.size, fontWeight: tokens.text.body.weightActive, color }}>
          {badge.text}
        </div>
        <div style={{ marginTop: 2, fontSize: tokens.text.badge.size, lineHeight: 1.6, color: tokens.textTertiary }}>
          {badge.detail}
        </div>
      </div>
    </div>
  );
}

function DrawerFooter(props: WorkDetailDrawerProps & { work: WorkItem }): React.ReactElement {
  const { work, onPreview, onFolder, onJumpPlan, onOpenFull } = props;
  const hasPlan = work.narration_plan_id !== null && work.narration_plan_id !== undefined && work.narration_plan_id !== '';
  return (
    <div style={{ display: 'flex', gap: tokens.spaceSm }}>
      <Button onClick={() => { onPreview(work); }}>预览</Button>
      <Button onClick={() => { onFolder(work); }}>文件夹</Button>
      <Tooltip title={hasPlan ? '' : '方案已删除，追溯链断'}>
        <Button disabled={!hasPlan} onClick={() => { onJumpPlan(work); }}>方案卡</Button>
      </Tooltip>
      <Button type="primary" style={{ marginLeft: 'auto' }} onClick={() => { onOpenFull(work); }}>
        完整详情
      </Button>
    </div>
  );
}

function SectionLabel({ children }: { children: React.ReactNode }): React.ReactElement {
  return (
    <div
      style={{
        fontSize: tokens.text.badge.size,
        color: tokens.textTertiary,
        marginBottom: tokens.spaceSm,
        letterSpacing: 0.3,
      }}
    >
      {children}
    </div>
  );
}

function MetaKey({ children }: { children: React.ReactNode }): React.ReactElement {
  return <dt style={{ color: tokens.textTertiary, fontSize: tokens.text.badge.size, paddingTop: 2 }}>{children}</dt>;
}

function MetaValue({
  children,
  mono = false,
  breakAll = false,
}: {
  children: React.ReactNode;
  mono?: boolean;
  breakAll?: boolean;
}): React.ReactElement {
  return (
    <dd
      style={{
        margin: 0,
        color: tokens.textSecondary,
        fontSize: tokens.text.badge.size,
        lineHeight: 1.7,
        fontFamily: mono ? tokens.fontFamilyMono : undefined,
        overflowWrap: breakAll ? 'anywhere' : undefined,
      }}
    >
      {children}
    </dd>
  );
}

function toneColor(tone: 'ok' | 'fail' | 'none' | 'warn'): string {
  if (tone === 'ok') return tokens.colorSuccess;
  if (tone === 'fail') return tokens.colorError;
  if (tone === 'warn') return tokens.colorWarning;
  return tokens.textTertiary;
}
