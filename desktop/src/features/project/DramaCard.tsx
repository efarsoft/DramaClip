/** 剧库海报卡（2026-12 改版）：固定四段信息槽，行动槽始终底对齐。
 *
 * 封面（3:4）+ 剧名 + 单行步骤轨 + meta + 底部动作；有无卡点都占同一高度，
 * 卡墙不再高低参差。阶段词汇/卡点文案/继续路由全部来自 stageState 纯函数，
 * 本组件只排版；管理菜单（重命名/复制/删除）沿用封面角位。
 */
import { Card, Dropdown } from 'antd';
import { memo, type ReactElement } from 'react';
import { useUiStore } from '../../stores/ui';
import type { Project } from '@dramaclip/protocol';
import { mediaUrl } from '../../services/client';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import type { MatrixRow } from '../home/matrixRows';
import { whenLabel } from '../home/relativeTime';
import { TONE_META } from '../stages/stageColors';
import { CardActionButton } from '../../components/CardActionButton';
import { DramaActionButton } from './DramaActionButton';
import { DramaStepRail } from './DramaStepRail';
import { menuFor, type MenuHandlers } from './dramaMenuItems';
import { MoreButton } from './MoreButton';

export interface DramaCardProps extends MenuHandlers {
  readonly row: MatrixRow;
  /** 成品/任务账缺席：成品数显示「—」，不拿 0 冒充。 */
  readonly factsMissing: boolean;
  /** 服务端当前时间（毫秒）；null = 任务账缺席，相对时间不显示。 */
  readonly serverTimeMs: number | null;
  readonly onOpen: (project: Project) => void;
  readonly onGoto: (route: string, project: Project) => void;
}

/** 渲染层优化：memo 防父组件状态变化时卡片级联重渲（props 不变即跳过）。 */
export const DramaCard = memo(function DramaCard(props: DramaCardProps): ReactElement {
  const { row, onOpen } = props;
  const { project, note } = row;
  const analysisPercent = useUiStore(
    (state) =>
      state.currentProjectId === project.id && state.analysisProgress !== null
        ? state.analysisProgress.percent
        : null,
  );
  const accent =
    note?.tone === 'error'
      ? tokens.colorError
      : note?.tone === 'warning'
        ? tokens.colorWarning
        : null;

  return (
    <Card
      hoverable
      onClick={() => {
        onOpen(project);
      }}
      style={{
        height: '100%',
        borderLeft: accent !== null ? `2px solid ${accent}` : undefined,
      }}
      styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column', height: '100%' } }}
    >
      <CoverArea project={project} percent={analysisPercent} handlers={props} />
      <CardBody {...props} />
    </Card>
  );
});

/** 封面区：3:4 海报 / 缺封面剧名水印、集数角标、管理菜单与分析进度。 */
function CoverArea({
  project,
  percent,
  handlers,
}: {
  readonly project: Project;
  readonly percent: number | null;
  readonly handlers: MenuHandlers;
}): ReactElement {
  return (
    <div
      style={{
        position: 'relative',
        aspectRatio: '3 / 4',
        overflow: 'hidden',
        background: `linear-gradient(135deg, ${tokens.bgElevated}, ${tokens.bgContainer})`,
      }}
    >
      {project.cover_path ? (
        <img
          src={mediaUrl(project.cover_path)}
          alt={project.name}
          style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
        />
      ) : (
        <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center' }}>
          <span
            aria-hidden
            style={{
              fontSize: tokens.glyph.empty,
              fontWeight: 800,
              letterSpacing: 6,
              color: tokens.textTertiary,
              opacity: 0.32,
              transform: 'translateY(-4px)',
            }}
          >
            {project.name.slice(0, 2)}
          </span>
        </div>
      )}

      <span
        aria-hidden
        style={{
          position: 'absolute',
          inset: 0,
          background: `linear-gradient(180deg, transparent 58%, ${tokens.posterPlate})`,
          pointerEvents: 'none',
        }}
      />

      {percent !== null && <CoverProgress percent={percent} />}

      <span
        style={{
          ...mixins.chip(),
          position: 'absolute',
          left: 9,
          bottom: 9,
          background: tokens.posterPlate,
          color: tokens.colorWhite,
        }}
      >
        {`${String(project.episode_count)} 集`}
      </span>

      <span
        style={{ position: 'absolute', top: 8, right: 8 }}
        onClick={(event) => {
          event.stopPropagation();
        }}
      >
        <Dropdown menu={{ items: menuFor(project, handlers) }} trigger={['click']}>
          <MoreButton />
        </Dropdown>
      </span>
    </div>
  );
}

/** 分析中进度：左上百分比胶囊 + 贴底细条（封顶 99 由服务端语义决定，本地再夹一次）。 */
function CoverProgress({ percent }: { readonly percent: number }): ReactElement {
  const shown = Math.min(percent, 99);
  return (
    <>
      <span
        style={{
          position: 'absolute',
          left: 9,
          top: 9,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          background: tokens.posterPlate,
          color: tokens.colorPrimary,
          fontSize: tokens.text.badge.size,
          fontWeight: 600,
          padding: '3px 9px',
          borderRadius: tokens.radiusChip,
        }}
      >
        {`分析中 ${String(shown)}%`}
      </span>
      <span
        aria-hidden
        style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 3, background: tokens.posterPlate }}
      >
        <span
          style={{
            display: 'block',
            height: '100%',
            width: `${String(Math.min(percent, 100))}%`,
            background: tokens.colorPrimary,
            transition: 'width 0.3s ease',
          }}
        />
      </span>
    </>
  );
}

/** 卡身：剧名 / 步骤轨 / meta / 固定行动槽，行动槽用 margin-top:auto 底对齐。 */
function CardBody({
  row,
  factsMissing,
  serverTimeMs,
  onOpen,
  onGoto,
}: DramaCardProps): ReactElement {
  const { project, note } = row;
  const time = serverTimeMs === null ? null : whenLabel(row.lastActivityMs, serverTimeMs);
  const actionRoute = note !== null ? note.route : row.cont.route;
  const actionLabel = note !== null ? note.actionLabel : row.cont.label;
  const actionTone = note !== null ? note.tone : 'default';

  return (
    <div
      style={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceSm,
        padding: `${tokens.spaceSm} ${tokens.spaceLg} ${tokens.spaceMd}`,
        minWidth: 0,
      }}
    >
      <CardActionButton
        ariaLabel={`打开剧《${project.name}》`}
        title={project.name}
        onClick={() => {
          onOpen(project);
        }}
        style={{
          display: 'block',
          width: '100%',
          fontSize: tokens.text.cardTitle.size,
          lineHeight: tokens.text.cardTitle.leading,
          fontWeight: 700,
          color: tokens.textPrimary,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          textAlign: 'left',
          padding: 0,
        }}
      >
        {project.name}
      </CardActionButton>

      <DramaStepRail stages={row.stages} note={note} />

      <div
        style={{
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          fontFamily: tokens.fontFamilyMono,
        }}
        title={project.source_path}
      >
        {`${String(project.episode_count)} 集 · ${factsMissing ? '—' : String(row.workCount)} 部成品${
          time !== null ? ` · ${time}` : ''
        }`}
      </div>

      <div
        style={{
          marginTop: 'auto',
          paddingTop: tokens.spaceXs,
          display: 'flex',
          alignItems: 'center',
          gap: tokens.spaceSm,
          minHeight: 34,
        }}
      >
        {note !== null ? (
          <span
            style={{
              flex: 1,
              minWidth: 0,
              display: 'flex',
              alignItems: 'center',
              gap: 7,
              color: TONE_META[note.tone].color,
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
            }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: tokens.radiusChip,
                background: TONE_META[note.tone].color,
                flex: 'none',
              }}
            />
            <span title={note.text} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {note.text}
            </span>
          </span>
        ) : (
          <span style={{ flex: 1, minWidth: 0 }} />
        )}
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
      </div>
    </div>
  );
}
