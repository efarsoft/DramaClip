/** 剧库列表档（密度档 list）：同一部剧压成一行——小封面 + 剧名/meta +
 * 单行步骤轨 + 卡点句 + 唯一主动作 + 管理菜单。
 *
 * 与海报卡、工作台矩阵共用 stageState 的数据与文案（共词汇不共组件）：
 * 列表行用 DramaStepRail 排版；主动作遵循「有卡点去处理卡点，否则继续」，
 * 不再同时摆两个去向相同的按钮。管理菜单（重命名/复制/删除）不阉割。
 */
import { Dropdown } from 'antd';
import type { CSSProperties, ReactElement } from 'react';
import type { Project } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { CoverThumb } from '../home/DramaMatrix';
import type { MatrixRow } from '../home/matrixRows';
import { whenLabel } from '../home/relativeTime';
import { TONE_META } from '../stages/stageColors';
import { DramaActionButton } from './DramaActionButton';
import { DramaStepRail } from './DramaStepRail';
import { menuFor, type MenuHandlers } from './dramaMenuItems';
import { MoreButton } from './MoreButton';

export interface LibraryListProps extends MenuHandlers {
  readonly rows: readonly MatrixRow[];
  /** 成品/任务账缺席：成品数与相对时间显示「—」，不拿 0 冒充。 */
  readonly factsMissing: boolean;
  readonly serverTimeMs: number | null;
  readonly onOpen: (project: Project) => void;
  readonly onGoto: (route: string, project: Project) => void;
}

export function LibraryList({
  rows,
  factsMissing,
  serverTimeMs,
  onOpen,
  onGoto,
  onRename,
  onDuplicate,
  onDelete,
}: LibraryListProps): ReactElement {
  const handlers: MenuHandlers = { onRename, onDuplicate, onDelete };
  return (
    <ul
      style={{
        listStyle: 'none',
        margin: 0,
        padding: 0,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceSm,
      }}
    >
      {rows.map((row) => (
        <ListRow
          key={row.project.id}
          row={row}
          factsMissing={factsMissing}
          serverTimeMs={serverTimeMs}
          onOpen={onOpen}
          onGoto={onGoto}
          handlers={handlers}
        />
      ))}
    </ul>
  );
}

interface ListRowProps {
  readonly row: MatrixRow;
  readonly factsMissing: boolean;
  readonly serverTimeMs: number | null;
  readonly onOpen: (project: Project) => void;
  readonly onGoto: (route: string, project: Project) => void;
  readonly handlers: MenuHandlers;
}

function ListRow({ row, factsMissing, serverTimeMs, onOpen, onGoto, handlers }: ListRowProps): ReactElement {
  const { project, note } = row;
  const style: CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    gap: tokens.spaceMd,
    borderRadius: tokens.radiusCard,
    border: `1px solid ${tokens.borderSecondary}`,
    background: tokens.bgContainer,
    padding: `${tokens.spaceSm} ${tokens.spaceLg}`,
    cursor: 'pointer',
  };
  const actionRoute = note !== null ? note.route : row.cont.route;
  const actionLabel = note !== null ? note.actionLabel : row.cont.label;
  const actionTone = note !== null ? note.tone : 'default';
  return (
    <li
      style={style}
      onClick={() => {
        onOpen(project);
      }}
    >
      <CoverThumb cover={project.cover_path} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 0, flex: 1 }}>
        <TitleLine row={row} factsMissing={factsMissing} serverTimeMs={serverTimeMs} />
        <DramaStepRail stages={row.stages} note={note} />
        {note !== null && (
          <span
            title={note.text}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 7,
              minWidth: 0,
              color: TONE_META[note.tone].color,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
            }}
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: tokens.radiusChip,
                background: TONE_META[note.tone].color,
                flex: 'none',
              }}
            />
            <span
              style={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {note.text}
            </span>
          </span>
        )}
      </div>
      <span
        style={{ flexShrink: 0 }}
        onClick={(event) => {
          event.stopPropagation();
        }}
      >
        <DramaActionButton
          tone={actionTone}
          onClick={() => {
            onGoto(actionRoute, project);
          }}
        >
          {actionLabel}
        </DramaActionButton>
      </span>
      <span
        style={{ flexShrink: 0 }}
        onClick={(event) => {
          event.stopPropagation();
        }}
      >
        <Dropdown menu={{ items: menuFor(project, handlers) }} trigger={['click']}>
          <MoreButton />
        </Dropdown>
      </span>
    </li>
  );
}

function TitleLine({
  row,
  factsMissing,
  serverTimeMs,
}: {
  row: MatrixRow;
  factsMissing: boolean;
  serverTimeMs: number | null;
}): ReactElement {
  const { project } = row;
  // 账缺时相对时间没有服务端尺子可量：显示「—」，不掺本机时钟
  const time = serverTimeMs === null ? '—' : whenLabel(row.lastActivityMs, serverTimeMs);
  const works = factsMissing ? '—' : String(row.workCount);
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
      <span
        style={{
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          fontWeight: 700,
          color: tokens.textPrimary,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
        title={project.name}
      >
        {project.name}
      </span>
      <span
        style={{
          marginLeft: 'auto',
          flexShrink: 0,
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textTertiary,
          fontFamily: tokens.fontFamilyMono,
        }}
      >
        {`${String(project.episode_count)} 集 · ${works} 部成品 · ${time}`}
      </span>
    </div>
  );
}
