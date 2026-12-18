/** 成片库高密度列表：缩略 + 角度/取材、汇总质检、时长大小、完成时间、发布回填、行操作。
 *  异常行左侧 2px 状态条；勾选与操作不冒泡到「打开详情抽屉」。 */
import { useState } from 'react';
import { Button, Checkbox, Tag, Tooltip } from 'antd';
import {
  FolderOpenOutlined,
  InfoCircleOutlined,
  PlayCircleOutlined,
  ProfileOutlined,
} from '@ant-design/icons';
import type { WorkItem } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { mediaUrl } from '../../services/client';
import { tokens } from '../../styles/theme';
import { WorkQcPill } from './WorkQcPill';
import {
  durationLabel,
  episodeLabel,
  formatDate,
  formatSize,
  formatWhen,
  publishCellState,
  splitAngle,
  workStateKey,
} from './worksView';

const GRID_COLUMNS =
  '30px 56px minmax(210px, 2.3fr) 158px 142px 104px 150px 118px';

export interface WorksListViewProps {
  works: readonly WorkItem[];
  covers: ReadonlyMap<string, string>;
  selectedIds: ReadonlySet<string>;
  allChecked: boolean;
  someChecked: boolean;
  onToggle: (id: string) => void;
  onToggleAll: () => void;
  onOpenDetail: (work: WorkItem) => void;
  onPreview: (work: WorkItem) => void;
  onJumpPlan: (work: WorkItem) => void;
  onFolder: (work: WorkItem) => void;
}

export function WorksListView(props: WorksListViewProps): React.ReactElement {
  const { works } = props;
  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: GRID_COLUMNS,
          gap: 12,
          alignItems: 'center',
          padding: `0 12px ${tokens.spaceSm}`,
          fontSize: tokens.text.badge.size,
          color: tokens.textTertiary,
        }}
      >
        <Checkbox
          aria-label="全选当前列表"
          checked={props.allChecked}
          indeterminate={props.someChecked && !props.allChecked}
          onChange={props.onToggleAll}
        />
        <span />
        <span>成片</span>
        <span>质检</span>
        <span>时长 · 大小</span>
        <span>完成时间</span>
        <span>发布</span>
        <span />
      </div>
      {works.map((work) => (
        <WorkRow key={work.id} work={work} {...props} />
      ))}
    </div>
  );
}

function WorkRow(props: WorksListViewProps & { work: WorkItem }): React.ReactElement {
  const {
    work, covers, selectedIds, onToggle, onOpenDetail,
    onPreview, onJumpPlan, onFolder,
  } = props;
  const [hover, setHover] = useState(false);
  const selected = selectedIds.has(work.id);
  const stateKey = workStateKey(work);
  const failBar = stateKey === 'failed'
    ? tokens.colorError
    : stateKey === 'partial'
      ? tokens.colorWarning
      : 'transparent';
  const modeText = modeLabel(work.narration_mode);
  const angleLabel = splitAngle(work.angle, modeText);
  const hasPlan = work.narration_plan_id !== null && work.narration_plan_id !== undefined && work.narration_plan_id !== '';

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => { onOpenDetail(work); }}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpenDetail(work);
        }
      }}
      onMouseEnter={() => { setHover(true); }}
      onMouseLeave={() => { setHover(false); }}
      style={{
        display: 'grid',
        gridTemplateColumns: GRID_COLUMNS,
        gap: 12,
        alignItems: 'center',
        padding: `10px 12px`,
        marginBottom: 4,
        borderRadius: tokens.radiusControl,
        border: `1px solid ${selected ? tokens.colorPrimary : hover ? tokens.borderSecondary : 'transparent'}`,
        borderLeft: `2px solid ${failBar}`,
        background: selected ? tokens.checkedSoft : hover ? tokens.bgElevated : 'transparent',
        cursor: 'pointer',
      }}
    >
      <span onClick={(event) => { event.stopPropagation(); }}>
        <Checkbox
          aria-label="选择这条成片"
          checked={selected}
          onChange={() => { onToggle(work.id); }}
        />
      </span>

      <Thumb work={work} cover={work.cover_path ?? covers.get(work.project_id)} />

      <div style={{ minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          {angleLabel.tag ? (
            <Tag color="gold" style={{ marginInlineEnd: 0, flexShrink: 0 }}>{angleLabel.tag}</Tag>
          ) : null}
          <span
            style={{
              color: tokens.textPrimary,
              fontSize: tokens.text.meta.size,
              fontWeight: tokens.text.body.weightActive,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {angleLabel.title}
          </span>
        </div>
        <div
          style={{
            marginTop: 3,
            fontSize: tokens.text.badge.size,
            color: tokens.textTertiary,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {[
            work.angle ? modeText : '',
            episodeLabel(work.episode_ids),
            formatWhen(work.completed_at),
          ]
            .filter((part) => part !== '')
            .join(' · ')}
        </div>
      </div>

      <WorkQcPill work={work} onOpen={() => { onOpenDetail(work); }} />

      <span style={{ fontFamily: tokens.fontFamilyMono, fontSize: tokens.text.badge.size, color: tokens.textSecondary, whiteSpace: 'nowrap' }}>
        {`${durationLabel(work.duration_s) || '—'} · ${formatSize(work.size_bytes)}`}
      </span>
      <span style={{ fontFamily: tokens.fontFamilyMono, fontSize: tokens.text.badge.size, color: tokens.textTertiary, whiteSpace: 'nowrap' }}>
        {formatDate(work.completed_at)}
      </span>

      <PublishCell work={work} />

      <div
        style={{ display: 'flex', alignItems: 'center', gap: 2, justifyContent: 'flex-end' }}
        onClick={(event) => { event.stopPropagation(); }}
      >
        <RowAction label="预览" onClick={() => { onPreview(work); }} icon={<PlayCircleOutlined />} />
        <RowAction label="打开所在文件夹" onClick={() => { onFolder(work); }} icon={<FolderOpenOutlined />} />
        <Tooltip title={hasPlan ? '方案卡' : '方案已删除，追溯链断'}>
          <span>
            <RowAction
              label="方案卡"
              disabled={!hasPlan}
              onClick={() => { onJumpPlan(work); }}
              icon={<ProfileOutlined />}
            />
          </span>
        </Tooltip>
        <RowAction label="自检与详情" onClick={() => { onOpenDetail(work); }} icon={<InfoCircleOutlined />} />
      </div>
    </div>
  );
}

function Thumb({ work, cover }: { work: WorkItem; cover?: string | null }): React.ReactElement {
  return (
    <div
      style={{
        position: 'relative',
        width: 56,
        height: 72,
        borderRadius: tokens.radiusThumb,
        overflow: 'hidden',
        background: tokens.posterBase,
        display: 'grid',
        placeItems: 'center',
      }}
    >
      {cover ? (
        <img src={mediaUrl(cover)} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
      ) : (
        <PlayCircleOutlined style={{ fontSize: tokens.glyph.railIcon, color: tokens.textTertiary }} />
      )}
      <span
        style={{
          position: 'absolute',
          inset: 'auto 0 0 0',
          padding: '1px 4px',
          fontSize: tokens.glyph.icon,
          fontFamily: tokens.fontFamilyMono,
          color: tokens.colorWhite,
          background: tokens.posterCaption,
          textAlign: 'center',
        }}
      >
        {durationLabel(work.duration_s) || '—'}
      </span>
    </div>
  );
}

function PublishCell({ work }: { work: WorkItem }): React.ReactElement {
  const state = publishCellState(work, Date.now());
  if (state === 'filled') {
    const retention = work.publish_data?.retention_pct;
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: tokens.text.badge.size, color: tokens.colorSuccess, whiteSpace: 'nowrap' }}>
        <Dot color={tokens.colorSuccess} />
        {`已回填${typeof retention === 'number' ? ` · 完播 ${String(Math.round(retention))}%` : ''}`}
      </span>
    );
  }
  if (state === 'due') {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: tokens.text.badge.size, color: tokens.colorInfo, whiteSpace: 'nowrap' }}>
        <Dot color={tokens.colorInfo} />
        待回填
      </span>
    );
  }
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: tokens.text.badge.size, color: tokens.textTertiary, whiteSpace: 'nowrap' }}>
      <Dot color={tokens.textTertiary} />
      未回填
    </span>
  );
}

function Dot({ color }: { color: string }): React.ReactElement {
  return <span style={{ width: 6, height: 6, borderRadius: tokens.radiusChip, background: color, flexShrink: 0 }} />;
}

function RowAction({
  label,
  icon,
  onClick,
  disabled = false,
}: {
  label: string;
  icon: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
}): React.ReactElement {
  return (
    <Tooltip title={label}>
      <Button
        type="text"
        size="small"
        aria-label={label}
        disabled={disabled}
        icon={icon}
        onClick={onClick}
        style={{ color: tokens.textSecondary }}
      />
    </Tooltip>
  );
}
