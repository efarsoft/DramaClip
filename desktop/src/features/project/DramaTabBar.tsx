/** 剧空间五段工作区导航：概览、素材分析、规划生成、审查方案、成片。
 *
 * 阶段灯仍复用 stageState 的服务端账本：规划与审查同属规划作业，成片对应 export。
 * 与旧 StageBar 不同，这里切换的是工作区面板，不是长滚动页面里的锚点。
 */
import { Link } from 'react-router-dom';
import type { CSSProperties, ReactElement } from 'react';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { dramaTabPath, type DramaTabId } from '../../app/routes';
import {
  type BlockNote,
  type StageKey,
  type StageMap,
  type StageState,
} from '../stages/stageState';
import { STATE_COLOR, TONE_META } from '../stages/stageColors';

interface DramaTabDef {
  readonly key: DramaTabId;
  readonly label: string;
  readonly stage?: StageKey;
}

const TABS: readonly DramaTabDef[] = [
  { key: 'overview', label: '概览' },
  { key: 'analysis', label: '素材分析', stage: 'analysis' },
  { key: 'planning', label: '规划生成', stage: 'planning' },
  { key: 'review', label: '审查方案', stage: 'planning' },
  { key: 'exports', label: '成片', stage: 'export' },
];

function activeTabOfStage(stage: StageKey): DramaTabId {
  if (stage === 'export') return 'exports';
  if (stage === 'planning') return 'planning';
  return 'analysis';
}

export interface DramaTabBarProps {
  readonly projectId: string;
  readonly current: DramaTabId;
  readonly stages: StageMap | null;
  readonly note: BlockNote | null;
  readonly activeStage: StageKey | null;
  readonly activeProgress: number | null;
}

export function DramaTabBar({
  projectId,
  current,
  stages,
  note,
  activeStage,
  activeProgress,
}: DramaTabBarProps): ReactElement {
  return (
    <nav aria-label="生产线阶段" style={{ display: 'flex', gap: tokens.spaceXs, flexWrap: 'wrap' }}>
      {TABS.map((tab) => {
        const stageState = tab.stage === undefined || stages === null ? null : stages[tab.stage];
        const tone = note !== null && tab.stage === note.stage ? note.tone : null;
        const progress =
          activeStage !== null &&
          tab.stage !== undefined &&
          activeTabOfStage(activeStage) === tab.key &&
          tab.stage === activeStage
            ? activeProgress
            : null;
        return (
          <TabLink
            key={tab.key}
            projectId={projectId}
            tab={tab}
            active={current === tab.key}
            state={stageState}
            tone={tone}
            progress={progress}
          />
        );
      })}
    </nav>
  );
}

function TabLink({
  projectId,
  tab,
  active,
  state,
  tone,
  progress,
}: {
  projectId: string;
  tab: DramaTabDef;
  active: boolean;
  state: StageState | null;
  tone: BlockNote['tone'] | null;
  progress: number | null;
}): ReactElement {
  const color = tone !== null
    ? TONE_META[tone].color
    : state === null
      ? tokens.textTertiary
      : STATE_COLOR[state];
  const style: CSSProperties = {
    flex: '1 1 0',
    minWidth: 112,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: tokens.spaceXs,
    padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
    borderRadius: tokens.radiusControl,
    border: `1px solid ${active ? tokens.colorPrimary : tokens.borderSecondary}`,
    background: active ? tokens.accentSoft : tokens.bgContainer,
    color: active ? tokens.colorPrimary : tokens.textSecondary,
    fontSize: tokens.text.meta.size,
    lineHeight: tokens.text.meta.leading,
    textDecoration: 'none',
    whiteSpace: 'nowrap',
  };

  return (
    <Link
      to={dramaTabPath(projectId, tab.key)}
      style={style}
      aria-current={active ? 'step' : undefined}
    >
      {tab.stage !== undefined && state !== null && (
        state === 'idle' ? (
          <span
            style={{
              ...mixins.statusDot(color),
              background: 'transparent',
              border: `1px solid ${color}`,
              boxShadow: 'none',
            }}
          />
        ) : (
          <span style={mixins.statusDot(color)} />
        )
      )}
      <span>{tab.label}</span>
      {state === 'unknown' ? <span>—</span> : null}
      {progress !== null ? (
        <span style={{ fontFamily: tokens.fontFamilyMono, fontVariantNumeric: 'tabular-nums' }}>
          {`· ${String(progress)}%`}
        </span>
      ) : null}
    </Link>
  );
}
