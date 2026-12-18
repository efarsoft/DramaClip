/** 我的剧矩阵：工作台主区第二块（2026-12 设计稿）。
 *
 * 一行一部剧：封面 + 剧名/meta + 四步流（分析→规划→审查→成片）+ 卡点句 + 行动按钮。
 * 「继续上次」那部剧置顶 + accentSoft 铺底 + 行动按钮转 primary；芯片只在 Hero 卡出现。
 */
import { PlayCircleFilled } from '@ant-design/icons';
import { Button } from 'antd';
import { useMemo, useState, type CSSProperties, type ReactElement } from 'react';
import type { JobInfo, Project, WorkItem } from '@dramaclip/protocol';
import { mediaUrl } from '../../services/client';
import { readLastDrama } from '../../stores/lastDrama';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { stageFlowOf } from './stageFlow';
import {
  buildMatrixRows,
  countByFilter,
  FILTERS,
  matchesFilter,
  sortRows,
  type MatrixFilter,
  type MatrixRow,
} from './matrixRows';
import { HomePanel } from './HomePanel';
import { whenLabel } from './relativeTime';

export interface DramaMatrixProps {
  readonly projects: readonly Project[];
  readonly works: readonly WorkItem[];
  readonly jobs: readonly JobInfo[];
  readonly serverTimeMs: number;
  /** 在跑芯片的悬停提示（stats.etaLabel 的量级外推）；'' 时不给 title。 */
  readonly etaLabel: string;
  readonly onNavigate: (route: string) => void;
}

export function DramaMatrix({ projects, works, jobs, serverTimeMs, etaLabel, onNavigate }: DramaMatrixProps): ReactElement {
  const [filter, setFilter] = useState<MatrixFilter>('all');
  const heroId = readLastDrama()?.id ?? null;
  const rows = useMemo(
    () => sortRows(buildMatrixRows(projects, works, jobs, serverTimeMs), heroId),
    [projects, works, jobs, serverTimeMs, heroId],
  );
  const shown = rows.filter((row) => matchesFilter(row, filter));

  const filters = (
    <div className="dc-drama-filters">
      {FILTERS.map((spec) => (
        <FilterChip
          key={spec.key}
          label={spec.label}
          count={countByFilter(rows, spec.key)}
          active={filter === spec.key}
          title={spec.key === 'running' ? etaLabel : ''}
          onClick={() => {
            setFilter(spec.key);
          }}
        />
      ))}
    </div>
  );

  return (
    <HomePanel
      title="我的剧"
      subtitle="按当前推进状态聚合，点击整行进入对应工作区"
      extra={filters}
    >
      {shown.length === 0 ? (
        <div className="dc-drama-empty">
          {projects.length === 0
            ? '还没有剧，点右上角「导入新剧」从素材文件夹建立第一部。'
            : '没有符合筛选的剧'}
        </div>
      ) : (
        <ul className="dc-drama-list">
          {shown.map((row) => (
            <MatrixRowView
              key={row.project.id}
              row={row}
              hero={row.project.id === heroId}
              serverTimeMs={serverTimeMs}
              onNavigate={onNavigate}
            />
          ))}
        </ul>
      )}
    </HomePanel>
  );
}

/** 聚合芯片即筛选器（卷三意见 05）：剧库工具条同款复用，词汇与计数口径一致。 */
export function FilterChip({
  label,
  count,
  active,
  title,
  onClick,
}: {
  label: string;
  count: number;
  active: boolean;
  title: string;
  onClick: () => void;
}): ReactElement {
  const style: CSSProperties = {
    ...mixins.chip(),
    display: 'inline-flex',
    alignItems: 'center',
    gap: tokens.spaceXs,
    border: 'none',
    cursor: 'pointer',
    fontFamily: 'inherit',
    background: active ? tokens.accentSoft : tokens.bgElevated,
    color: active ? tokens.colorPrimary : tokens.textSecondary,
  };
  return (
    <button
      type="button"
      className={`dc-drama-chip${active ? ' is-on' : ''}`}
      style={style}
      title={title === '' ? undefined : title}
      onClick={onClick}
    >
      {label} {String(count)}
    </button>
  );
}

function MatrixRowView({
  row,
  hero,
  serverTimeMs,
  onNavigate,
}: {
  row: MatrixRow;
  hero: boolean;
  serverTimeMs: number;
  onNavigate: (route: string) => void;
}): ReactElement {
  const style: CSSProperties = {
    display: 'grid',
    gridTemplateColumns: '44px minmax(0, 1.35fr) minmax(190px, 0.9fr) minmax(150px, 0.72fr) auto',
    alignItems: 'center',
    gap: tokens.spaceMd,
    borderRadius: tokens.radiusCard,
    border: `1px solid ${tokens.borderSecondary}`,
    background: hero ? tokens.accentSoft : tokens.bgContainer,
    padding: `${tokens.spaceSm} ${tokens.spaceLg}`,
    cursor: 'pointer',
  };
  return (
    <li
      className={`dc-drama-row${hero ? ' is-hero' : ''}`}
      style={style}
      tabIndex={0}
      onClick={() => {
        onNavigate(row.cont.route);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          onNavigate(row.cont.route);
        }
      }}
    >
      <CoverThumb cover={row.project.cover_path} />
      <div className="dc-drama-main" style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0 }}>
        <RowTitle row={row} />
        <RowMeta row={row} serverTimeMs={serverTimeMs} />
      </div>
      <StageFlow steps={stageFlowOf(row.stages, row.workCount)} />
      <RowNote row={row} serverTimeMs={serverTimeMs} />
      <Button
        size="small"
        type={hero ? 'primary' : 'default'}
        style={{ flexShrink: 0 }}
        onClick={(event) => {
          event.stopPropagation();
          onNavigate(row.cont.route);
        }}
      >
        {row.cont.label}
      </Button>
    </li>
  );
}

function RowTitle({ row }: { row: MatrixRow }): ReactElement {
  return (
    <span
      className="dc-drama-name"
      style={{
        fontSize: tokens.text.body.size,
        lineHeight: tokens.text.body.leading,
        fontWeight: 600,
        color: tokens.textPrimary,
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
      }}
      title={row.project.name}
    >
      {row.project.name}
    </span>
  );
}

/** meta 行：分析账在就说已分析集数，不在就退回成品数——两句都是真话，不编第三句。 */
function RowMeta({ row, serverTimeMs }: { row: MatrixRow; serverTimeMs: number }): ReactElement {
  const analyzed = row.project.analyzed_count;
  const middle = typeof analyzed === 'number'
    ? `${String(analyzed)} 集已分析`
    : `${String(row.workCount)} 部成片`;
  return (
    <span
      style={{
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        color: tokens.textTertiary,
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
      }}
    >
      {`${String(row.project.episode_count)} 集 · ${middle} · ${whenLabel(row.lastActivityMs, serverTimeMs)}`}
    </span>
  );
}

/** 卡点句芯片：设计稿三档（warn=要确认，info=进行中，中性=沉淀信息）。
 *  BlockNote 的 tone error/warning 归 warn，action 归 info；无卡点但有成品时补中性句。 */
function RowNote({ row, serverTimeMs }: { row: MatrixRow; serverTimeMs: number }): ReactElement {
  const note = row.note;
  const text = note !== null
    ? note.text
    : row.lastWorkMs > 0
      ? `最近成片 ${whenLabel(row.lastWorkMs, serverTimeMs)}`
      : '还没有卡点';
  const tone = note === null
    ? ''
    : note.tone === 'error' || note.tone === 'warning'
      ? ' warn'
      : ' info';
  return (
    <span
      className={`dc-drama-note${tone}`}
      style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
      title={text}
    >
      {text}
    </span>
  );
}

function StageFlow({ steps }: { steps: ReturnType<typeof stageFlowOf> }): ReactElement {
  return (
    <span className="dc-stage-flow" aria-label="推进阶段">
      {steps.map((step, index) => (
        <span key={step.key} style={{ display: 'flex', alignItems: 'center' }}>
          {index > 0 && <i className="dc-stage-line" aria-hidden="true" />}
          <span className={`dc-stage${step.state === 'done' ? ' is-done' : ''}${step.state === 'current' ? ' is-current' : ''}`}>
            <i className="dc-stage-dot" aria-hidden="true" />
            {step.label}
          </span>
        </span>
      ))}
    </span>
  );
}

export function CoverThumb({ cover }: { cover: string | null | undefined }): ReactElement {
  return (
    <span
      className="dc-drama-poster"
      style={{
        width: 40,
        height: 56,
        borderRadius: tokens.radiusThumb,
        overflow: 'hidden',
        flexShrink: 0,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: tokens.accentSoft,
        color: tokens.colorPrimary,
      }}
    >
      {/* 真值判断挡掉 null/''（库内 NULL 原样过线）：缺封面走占位，不请求 mediaUrl(null) */}
      {cover ? (
        <img src={mediaUrl(cover)} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
      ) : (
        <PlayCircleFilled style={{ fontSize: tokens.glyph.poster }} />
      )}
    </span>
  );
}
