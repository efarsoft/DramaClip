/** 成品海报卡（成片库海报视图）：3:4 封面 + 模式/时长/质检角标，hover 浮出常用操作。
 *
 *  降噪口径与改版原型一致：四项自检徽章不再铺满卡面，状态收敛为封面左下角一枚短角标，
 *  度量原文进列表抽屉/详情页；卡身只留标题、取材时间、剧名与体积三行。
 *  `SelfCheckChip` 仍供成片详情的自检分区使用（三态三种视觉，意见08）。
 */
import { useState, type CSSProperties, type ReactElement } from 'react';
import { Button, Checkbox, Tag, Tooltip } from 'antd';
import {
  CheckOutlined,
  CloseOutlined,
  FolderOpenOutlined,
  MinusOutlined,
  PlayCircleOutlined,
  ProfileOutlined,
} from '@ant-design/icons';
import type { WorkItem } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { CardActionButton } from '../../components/CardActionButton';
import { StatusChip } from '../../components/StatusChip';
import { mediaUrl } from '../../services/client';
import { layout, tokens } from '../../styles/theme';
import {
  durationLabel,
  episodeLabel,
  formatSize,
  formatWhen,
  modeColor,
  splitAngle,
  workStateKey,
  type SelfCheckBadge,
  type WorksFilterKey,
} from './worksView';

export interface WorkCardActions {
  readonly onOpen: () => void;
  readonly onPreview: () => void;
  readonly onJumpPlan: () => void;
  readonly onFolder: () => void;
  readonly onToggleSelect: () => void;
}

export function WorkCard({
  work,
  projectCover,
  selected,
  actions,
}: {
  work: WorkItem;
  projectCover?: string | null;
  selected: boolean;
  actions: WorkCardActions;
}): ReactElement {
  const [hover, setHover] = useState(false);
  return (
    <div
      onClick={actions.onOpen}
      onMouseEnter={() => { setHover(true); }}
      onMouseLeave={() => { setHover(false); }}
      style={{
        background: tokens.bgContainer,
        border: `1px solid ${selected ? tokens.colorPrimary : tokens.borderSecondary}`,
        boxShadow: selected || hover ? tokens.shadowPop : 'none',
        transform: hover ? 'translateY(-2px)' : 'none',
        transition: 'border-color .12s, transform .12s, box-shadow .12s',
        borderRadius: tokens.radiusCard,
        overflow: 'hidden',
        cursor: 'pointer',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <WorkPoster
        work={work}
        cover={work.cover_path ?? projectCover}
        selected={selected}
        hover={hover}
        onToggleSelect={actions.onToggleSelect}
        onPreview={actions.onPreview}
        onFolder={actions.onFolder}
        onJumpPlan={actions.onJumpPlan}
      />
      <CardBody work={work} onOpen={actions.onOpen} />
    </div>
  );
}

/** 卡身三行：角度短 Tag + 标题；取材 · 时间；剧名 + 体积。 */
function CardBody({ work, onOpen }: { work: WorkItem; onOpen: () => void }): ReactElement {
  const modeText = modeLabel(work.narration_mode);
  const angle = splitAngle(work.angle, modeText);
  const subLine = [
    episodeLabel(work.episode_ids),
    formatWhen(work.completed_at),
  ]
    .filter((part) => part !== '')
    .join(' · ');
  return (
    <div
      style={{
        padding: `${tokens.spaceSm} ${tokens.spaceMd} ${tokens.spaceMd}`,
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        {angle.tag ? (
          <Tag color="gold" style={{ marginInlineEnd: 0, flexShrink: 0 }}>{angle.tag}</Tag>
        ) : null}
        <CardActionButton
          ariaLabel={`打开成片详情：${angle.title}`}
          onClick={onOpen}
          style={{ display: 'inline-flex', minWidth: 0 }}
        >
          <span
            style={{
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              color: tokens.textPrimary,
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              fontWeight: tokens.text.body.weightActive,
            }}
          >
            {angle.title}
          </span>
        </CardActionButton>
      </div>
      <span
        style={{
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
      >
        {subLine}
      </span>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: tokens.spaceSm,
          marginTop: 1,
          fontSize: tokens.text.badge.size,
          color: tokens.textTertiary,
        }}
      >
        <span
          style={{
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {work.project_name}
        </span>
        <span style={{ fontFamily: tokens.fontFamilyMono, flexShrink: 0 }}>
          {formatSize(work.size_bytes)}
        </span>
      </div>
    </div>
  );
}

/** 封面：3:4 竖幅；左上模式、右下时长、左下质检角标、右上勾选，hover 浮出圆形操作。 */
function WorkPoster({
  work,
  cover,
  selected,
  hover,
  onToggleSelect,
  onPreview,
  onFolder,
  onJumpPlan,
}: {
  work: WorkItem;
  cover?: string | null;
  selected: boolean;
  hover: boolean;
  onToggleSelect: () => void;
  onPreview: () => void;
  onFolder: () => void;
  onJumpPlan: () => void;
}): ReactElement {
  return (
    <div
      className="work-poster"
      style={{ position: 'relative', aspectRatio: '3 / 4', background: tokens.posterBase }}
    >
      <PosterArt cover={cover} mode={work.narration_mode} />
      <span style={{ position: 'absolute', inset: 0, background: tokens.posterScrim }} />

      <span style={{ ...posterChipBase(), left: 8, top: 8, background: tokens.posterCaption, color: tokens.colorWhite }}>
        {modeLabel(work.narration_mode)}
      </span>
      <span
        style={{
          ...posterChipBase(),
          right: 8,
          bottom: 8,
          background: tokens.posterCaption,
          color: tokens.colorWhite,
          fontFamily: tokens.fontFamilyMono,
        }}
      >
        {durationLabel(work.duration_s) || '—'}
      </span>

      <QcCorner stateKey={workStateKey(work)} />
      <SelectPlate selected={selected} visible={hover || selected} onToggleSelect={onToggleSelect} />
      <HoverActions
        visible={hover}
        hasPlan={work.narration_plan_id !== null && work.narration_plan_id !== undefined && work.narration_plan_id !== ''}
        onPreview={onPreview}
        onFolder={onFolder}
        onJumpPlan={onJumpPlan}
      />
    </div>
  );
}

function PosterArt({ cover, mode }: { cover?: string | null; mode?: string }): ReactElement {
  if (cover) {
    return (
      <img
        src={mediaUrl(cover)}
        alt=""
        style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }}
      />
    );
  }
  return (
    <PlayCircleOutlined
      style={{
        fontSize: tokens.glyph.poster,
        color: modeColor(mode),
        position: 'absolute',
        inset: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
    />
  );
}

const QC_CORNER: Record<WorksFilterKey, { label: string; color: string; icon: ReactElement | null }> = {
  passed: { label: '通过', color: tokens.colorSuccess, icon: <CheckOutlined /> },
  failed: { label: '异常', color: tokens.colorError, icon: <CloseOutlined /> },
  partial: { label: '未量全', color: tokens.colorWarning, icon: <MinusOutlined /> },
  unchecked: { label: '未检', color: tokens.textTertiary, icon: null },
  all: { label: '', color: tokens.textTertiary, icon: null },
};

/** 海报左下质检短角标：深色托底保证压在封面上可读，颜色只做状态强调。 */
function QcCorner({ stateKey }: { stateKey: WorksFilterKey }): ReactElement | null {
  if (stateKey === 'all') return null;
  const corner = QC_CORNER[stateKey];
  return (
    <span
      style={{
        ...posterChipBase(),
        left: 8,
        bottom: 8,
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        background: tokens.posterPlate,
        color: corner.color,
      }}
    >
      {corner.icon}
      {corner.label}
    </span>
  );
}

/** 勾选底板：默认隐入封面，hover 或已选时出现；点击不冒泡到整卡打开。 */
function SelectPlate({
  selected,
  visible,
  onToggleSelect,
}: {
  selected: boolean;
  visible: boolean;
  onToggleSelect: () => void;
}): ReactElement {
  return (
    <span
      onClick={(event) => {
        event.stopPropagation();
      }}
      style={{
        position: 'absolute',
        right: 8,
        top: 8,
        display: 'flex',
        padding: `${String(layout.posterChip.paddingBlock)}px ${String(layout.posterChip.paddingInline)}px`,
        borderRadius: tokens.radiusThumb,
        background: selected ? tokens.colorPrimary : tokens.posterPlate,
        opacity: visible ? 1 : 0,
        transition: 'opacity .12s',
      }}
    >
      <Checkbox checked={selected} onChange={onToggleSelect} aria-label="选择这条成片" />
    </span>
  );
}

/** hover 居中操作层：透明时不拦截指针；圆形按钮自带海报托底。 */
function HoverActions({
  visible,
  hasPlan,
  onPreview,
  onFolder,
  onJumpPlan,
}: {
  visible: boolean;
  hasPlan: boolean;
  onPreview: () => void;
  onFolder: () => void;
  onJumpPlan: () => void;
}): ReactElement {
  const stop = (run: () => void) => (event: React.MouseEvent): void => {
    event.stopPropagation();
    run();
  };
  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 10,
        background: tokens.posterScrim,
        opacity: visible ? 1 : 0,
        pointerEvents: visible ? 'auto' : 'none',
        transition: 'opacity .15s',
      }}
    >
      <RoundAction title="预览" label="预览" onClick={stop(onPreview)} icon={<PlayCircleOutlined />} />
      <RoundAction title="打开所在文件夹" label="打开所在文件夹" onClick={stop(onFolder)} icon={<FolderOpenOutlined />} />
      <Tooltip title={hasPlan ? '方案卡' : '方案已删除，追溯链断'}>
        <span>
          <RoundAction
            title="方案卡"
            label="方案卡"
            disabled={!hasPlan}
            onClick={stop(onJumpPlan)}
            icon={<ProfileOutlined />}
          />
        </span>
      </Tooltip>
    </div>
  );
}

function RoundAction({
  title,
  label,
  icon,
  disabled = false,
  onClick,
}: {
  title: string;
  label: string;
  icon: ReactElement;
  disabled?: boolean;
  onClick: (event: React.MouseEvent) => void;
}): ReactElement {
  return (
    <Button
      type="text"
      title={title}
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      icon={icon}
      style={{
        width: 40,
        height: 40,
        borderRadius: tokens.radiusChip,
        background: tokens.posterPlate,
        border: `1px solid ${tokens.borderSecondary}`,
        color: tokens.colorWhite,
        display: 'grid',
        placeItems: 'center',
      }}
    />
  );
}

function posterChipBase(): CSSProperties {
  return {
    position: 'absolute',
    fontSize: tokens.text.badge.size,
    lineHeight: tokens.text.badge.leading,
    padding: `${String(layout.posterChip.paddingBlock)}px ${String(layout.posterChip.paddingInline)}px`,
    borderRadius: tokens.radiusChip,
    whiteSpace: 'nowrap',
  };
}

/** 单项自检徽章：三态三种视觉，tooltip 里是度量原文（不截断）。
 *  视觉一律走 `StatusChip`（G2）：绿勾实底 / 越界软底红 / 未测空心灰，别在这里再写一套色。 */
export function SelfCheckChip({ badge }: { badge: SelfCheckBadge }): ReactElement {
  if (badge.tone === 'ok') {
    return (
      <StatusChip tone="success" variant="solid" hint={badge.detail}>
        {badge.text}
      </StatusChip>
    );
  }
  if (badge.tone === 'fail') {
    return (
      <StatusChip tone="error" hint={badge.detail}>
        {badge.text}
      </StatusChip>
    );
  }
  return (
    <StatusChip tone="none" variant="outline" hint={badge.detail}>
      {badge.text}
    </StatusChip>
  );
}
