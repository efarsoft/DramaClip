/** 有剧时的首页仪表盘：问候、KPI、继续上次、我的剧与右栏（2026-12 设计稿）。 */
import { Button } from 'antd';
import { useMemo, type ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ModelInfo } from '@dramaclip/protocol';
import { readLastDrama } from '../../stores/lastDrama';
import { DramaMatrix } from './DramaMatrix';
import { HomeHero } from './HomeHero';
import { HomeKpiGrid } from './HomeKpiGrid';
import { HomeQueuePanel, RecentWorksPanel } from './HomeSidePanels';
import { buildMatrixRows, sortRows } from './matrixRows';
import { exportQueueStats, type WorkbenchStats } from './stats';
import { TodoList } from './TodoList';
import type { WorkbenchData } from './useWorkbench';
import type { TodoItem } from './todos';
import './homeWorkspace.css';

const WEEK_MS = 7 * 86_400_000;

export interface HomeDashboardProps {
  readonly eyebrow: string;
  readonly title: string;
  readonly subtitle: string;
  readonly data: WorkbenchData;
  readonly stats: WorkbenchStats;
  readonly todos: readonly TodoItem[];
  readonly creating: boolean;
  readonly onCreate: () => void;
  readonly onRestartService: () => void;
}

/** env-strip 一行版的环境判定（取代原整块 EnvPanel）：models 账不在场时保持沉默（null）。 */
function envReadyOf(models: readonly ModelInfo[] | null, llmBaseUrl: string, ttsEngine: string): boolean | null {
  if (models === null) return null;
  const llmOk = llmBaseUrl !== '';
  const asr = models.find((m) => m.required);
  const asrOk = asr?.status === 'installed';
  const ttsOk = ttsEngine !== 'audiocpp' || models.some((m) => m.engine === 'audiocpp' && m.status === 'installed');
  return llmOk && asrOk && ttsOk;
}

export function HomeDashboard({
  eyebrow,
  title,
  subtitle,
  data,
  stats,
  todos,
  creating,
  onCreate,
  onRestartService,
}: HomeDashboardProps): ReactElement {
  const navigate = useNavigate();
  const rows = useMemo(
    () => sortRows(buildMatrixRows(data.projects, data.works, data.jobs, data.serverTimeMs), readLastDrama()?.id ?? null),
    [data.projects, data.works, data.jobs, data.serverTimeMs],
  );
  const hero = rows[0] ?? null;

  const episodeTotal = data.projects.reduce((sum, project) => sum + project.episode_count, 0);
  const analysisKnown = data.projects.every((project) => typeof project.analyzed_count === 'number');
  const analyzedTotal = data.projects.reduce((sum, project) => sum + (project.analyzed_count ?? 0), 0);
  const analysisPercent = episodeTotal > 0 && analysisKnown
    ? Math.round((analyzedTotal / episodeTotal) * 100)
    : null;
  const recentDramaCount = rows.filter((row) => data.serverTimeMs - row.lastActivityMs <= WEEK_MS).length;
  const exportQueue = useMemo(
    () => exportQueueStats(data.jobs, data.jobsAvailable, data.serverTimeMs),
    [data.jobs, data.jobsAvailable, data.serverTimeMs],
  );

  return (
    <div className="dc-home-scroll">
      <div className="dc-home">
        <section className="dc-home-head">
          <div>
            <div className="dc-home-eyebrow">{eyebrow}</div>
            <h1 className="dc-home-title">{title}</h1>
            <div className="dc-home-sub">{subtitle}</div>
          </div>
          <div className="dc-home-actions">
            <Button
              onClick={() => {
                void navigate('/works');
              }}
            >
              进入成片库
            </Button>
            <Button
              type="primary"
              loading={creating}
              onClick={onCreate}
            >
              导入新剧
            </Button>
          </div>
        </section>

        <HomeKpiGrid
          stats={stats}
          recentDramaCount={recentDramaCount}
          analysisPercent={analysisPercent}
          analyzedTotal={analyzedTotal}
          episodeTotal={episodeTotal}
          pendingReview={data.pendingReview}
          exportQueue={exportQueue}
        />

        <div className="dc-home-grid">
          <div className="dc-home-col">
            {hero && (
              <HomeHero row={hero} serverTimeMs={data.serverTimeMs} analysisKnown={analysisKnown} />
            )}
            <DramaMatrix
              projects={data.projects}
              works={data.works}
              jobs={data.jobs}
              serverTimeMs={data.serverTimeMs}
              etaLabel={stats.runningEtaLabel}
              onNavigate={(route) => {
                void navigate(route);
              }}
            />
          </div>

          <div className="dc-home-col">
            <TodoList
              items={todos}
              envReady={envReadyOf(data.models, data.llmBaseUrl, data.ttsEngine)}
              onNavigate={(path) => {
                void navigate(path);
              }}
              onRestartService={onRestartService}
            />
            <HomeQueuePanel />
            <RecentWorksPanel
              works={data.works}
              serverTimeMs={data.serverTimeMs}
              onNavigate={(path) => {
                void navigate(path);
              }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
