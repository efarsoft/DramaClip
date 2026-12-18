/** 项目详情工作台：步骤导航 + 转写档位 + 左素材列表 + 右复合面板（分割线可拖拽）。 */
import { useMemo } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Alert, App as AntdApp } from 'antd';
import type { AnalysisResults, Project } from '@dramaclip/protocol';
import { dramaProducePath } from '../../app/routes';
import { analysisApi, revealInFolder } from '../../services/client';
import { layout, tokens } from '../../styles/theme';
import {
  analysisErrorsOf,
  highlightCountsOf,
  prescreenCoverage,
  prescreenScoresOf,
} from './analysisView';
import { useAnalysisWorkspace } from './useAnalysisWorkspace';
import { useEpisodeOrder } from './useEpisodeOrder';
import { useProjectDetail, useEpisodeReorder } from './useProjectDetail';
import { useSplitDrag } from './useSplit';
import { useTranscribeTier } from './useTranscribeTier';
import { HOTWORDS_KEY, HotwordsBar } from './HotwordsBar';
import './analysisWorkspace.css';

/** 本剧热词原文（project.settings 里的 unknown 收成 string；非字符串=未录入）。 */
function hotwordsOf(project: Project | null): string {
  const raw = project?.settings?.[HOTWORDS_KEY];
  return typeof raw === 'string' ? raw : '';
}
import { WorkbenchHeader } from './WorkbenchHeader';
import { PageFooter } from '../../components/layout/PageKit';
import { EpisodeListPanel } from './EpisodeListPanel';
import { EpisodeDetail } from './EpisodeDetail';

/** 分析工作台（挂在剧空间 `/drama/:id` 的分析区块，锚点 focus=analysis）。 */
export function WorkbenchPage() {
  const { projectId = '' } = useParams();
  const { message } = AntdApp.useApp();
  const workspace = useAnalysisWorkspace(projectId);
  const { project, reloadProject } = useProjectDetail(projectId);
  const onReorder = useEpisodeReorder(projectId, reloadProject);
  const onTierError = (text: string): void => {
    message.error(`转写档位没存上：${text}`);
  };
  const tierState = useTranscribeTier(projectId, project, onTierError);

  const running = workspace.job?.status === 'running' || workspace.job?.status === 'pending';
  const doneCount = workspace.episodes.filter((episode) => episode.status === 'done').length;
  return (
    <div className="dc-an">
      <div id="drama-section-intake" className="dc-an-top">
        <div className="dc-an-workbar">
          <WorkbenchHeader
            project={project}
            total={workspace.episodes.length}
            doneCount={doneCount}
            running={running}
            progressPercent={running && workspace.job !== null ? workspace.job.progress : 0}
            jobType={workspace.job?.job_type}
            jobMessage={workspace.job?.message}
            selectedCount={workspace.selectedIds.length}
            canStart={workspace.canStart}
            tier={tierState.tier}
            onTierChange={tierState.setTier}
            onBatchAnalyze={() => {
              const action = tierState.tier === 'recommended' ? workspace.startPrescreen : () => workspace.start(false);
              startAnalysis(action, message);
            }}
            onRetranscribe={() => {
              startAnalysis(() => workspace.start(true), message);
            }}
            onCancel={() => {
              startAnalysis(workspace.cancel, message);
            }}
            onExportTranscripts={() => {
              exportTranscripts(projectId, message);
            }}
          />
        </div>
        <div className="dc-an-subbar">
          <HotwordsBar
            projectId={projectId}
            value={hotwordsOf(project)}
            onSaved={() => {
              void reloadProject();
            }}
          />
        </div>
        <CoverageAlert results={workspace.results} />
      </div>
      <div id="drama-section-analysis" className="dc-an-main">
        <TwoColumns
          projectId={projectId}
          episodes={workspace.episodes}
          results={workspace.results}
          activeEpisodeId={workspace.activeEpisodeId}
          selectedIds={workspace.selectedIds}
          running={running}
          jobType={workspace.job?.job_type}
          defaultLimit={workspace.defaultSelectionLimit}
          prescreenHighline={workspace.prescreenHighline}
          onActivate={workspace.setActiveEpisodeId}
          onToggle={workspace.toggleSelected}
          onReorder={onReorder}
          onReload={() => {
            void workspace.reload();
          }}
        />
        <div className="dc-an-footer">
          <WorkbenchFooter projectId={projectId} doneCount={doneCount} />
        </div>
      </div>
    </div>
  );
}

/** 金色覆盖度告警（静默清单第 1 条·输入覆盖度）：预筛只放行一部分集时必须说出口，
 * 不说不等于没发生——其余集的台词根本没进模型视野。导出供单测直钉。 */
export function CoverageAlert({ results }: { results: AnalysisResults | null }): React.ReactElement | null {
  const coverage = prescreenCoverage(results);
  if (coverage === null || coverage.notRecommended === 0) return null;
  return (
    <Alert
      type="warning"
      showIcon
      title={`预筛只放行 ${String(coverage.recommended)}/${String(coverage.prescreened)} 集进入精转——放行按集序连续取前 N 集；其余 ${String(coverage.notRecommended)} 集的台词没有进入模型视野，改选「全部精转」重跑可补齐`}
    />
  );
}

function WorkbenchFooter({ projectId, doneCount }: { projectId: string; doneCount: number }): React.ReactElement {
  const navigate = useNavigate();
  return (
    <PageFooter
      canProceed={doneCount > 0}
      proceedHint={
        doneCount === 0
          ? '完成至少一集分析后进入规划生成'
          : `已完成 ${String(doneCount)} 集 · 下一步配置取材范围和出片模式`
      }
      lockedHint="完成至少一集分析后解锁"
      nextLabel="规划生成"
      onPrev={() => {
        void navigate('/dramas');
      }}
      onNext={() => {
        void navigate(dramaProducePath(projectId));
      }}
    />
  );
}

function startAnalysis(
  start: () => Promise<void>,
  message: { error: (text: string) => void },
): void {
  start().catch((error: unknown) => {
    message.error(error instanceof Error ? error.message : String(error));
  });
}

/** 全部已分析集一次性导出（逐集 SRT + 全剧台词 TXT），完成自动打开导出目录。 */
function exportTranscripts(
  projectId: string,
  message: { success: (text: string) => void; error: (text: string) => void },
): void {
  analysisApi
    .exportTranscripts(projectId)
    .then((result) => {
      message.success(
        `已导出 ${String(result.exported)} 集转写${result.skipped > 0 ? `（跳过未分析 ${String(result.skipped)} 集）` : ''}`,
      );
      void revealInFolder(result.txt_path);
    })
    .catch((error: unknown) => {
      message.error(error instanceof Error ? error.message : String(error));
    });
}

interface TwoColumnsProps {
  projectId: string;
  episodes: ReturnType<typeof useAnalysisWorkspace>['episodes'];
  results: ReturnType<typeof useAnalysisWorkspace>['results'];
  activeEpisodeId: string | null;
  selectedIds: readonly string[];
  running: boolean;
  /** 在跑作业类型（analysis/prescreen）：左栏运行中角标据此写「预筛中」而不是「分析中」。 */
  jobType: string | undefined;
  /** 首进默认勾选集数（`analysis.full_threshold`），列表头明写，别让「为什么只勾了 15 集」靠猜。 */
  defaultLimit: number;
  /** 预筛高分线（`analysis.prescreen_threshold`）：行内「高分」标注用，不决定放行。 */
  prescreenHighline: number;
  onActivate: (id: string) => void;
  onToggle: (id: string, checked: boolean) => void;
  onReorder: (orderedIds: string[]) => void;
  onReload: () => void;
}

function TwoColumns(props: TwoColumnsProps): React.ReactElement {
  const { pct, containerRef, onHandleDown } = useSplitDrag();
  const order = useEpisodeOrder(props.episodes, props.onReorder);
  // 派生值挂 useMemo：分栏拖拽每个 mousemove 重渲染本组件，新对象引用会把
  // 两个 memo 化 pane 的跳渲染击穿（宽度动画只该动 wrapper，不动集行与详情）。
  const highlightCounts = useMemo(() => highlightCountsOf(props.results), [props.results]);
  const errors = useMemo(() => analysisErrorsOf(props.results), [props.results]);
  const prescreenScores = useMemo(() => prescreenScoresOf(props.results), [props.results]);
  return (
    <div
      ref={containerRef}
      className="dc-an-split"
      style={{ flex: 1, minHeight: 0, display: 'flex', alignItems: 'stretch' }}
    >
      <div
        className="dc-an-rail"
        style={{ width: `${String(pct)}%`, minWidth: layout.split.minWidth, overflowY: 'auto' }}
      >
        <EpisodeListPanel
          orderedIds={order.orderedIds}
          byId={order.byId}
          highlightCounts={highlightCounts}
          errors={errors}
          activeEpisodeId={props.activeEpisodeId}
          selectedIds={props.selectedIds}
          running={props.running}
          jobType={props.jobType}
          defaultLimit={props.defaultLimit}
          prescreenScores={prescreenScores}
          prescreenHighline={props.prescreenHighline}
          onActivate={props.onActivate}
          onToggle={props.onToggle}
          dragIndex={order.dragIndex}
          overIndex={order.overIndex}
          setOverIndex={order.setOverIndex}
          onDragStart={order.onDragStart}
          onDrop={order.drop}
          onMove={order.move}
        />
      </div>
      <div
        onPointerDown={onHandleDown}
        className="dc-an-resizer"
        style={{ width: layout.split.handle, cursor: 'col-resize', flexShrink: 0, background: tokens.borderSecondary }}
      />
      <div className="dc-an-center" style={{ flex: 1, minWidth: 0, overflowY: 'auto', paddingLeft: layout.split.paddingX }}>
        <EpisodeDetail
          projectId={props.projectId}
          episodes={props.episodes}
          activeEpisodeId={props.activeEpisodeId}
          results={props.results}
          onReload={props.onReload}
        />
      </div>
    </div>
  );
}
