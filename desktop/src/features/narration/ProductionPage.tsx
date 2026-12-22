/** 剧空间生产区：规划生成、方案审查、本剧成片记录三个保活子面板。 */
import type { CSSProperties, ReactElement, RefObject } from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Button } from 'antd';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import type { Episode, ExportJob, NarrationMode, Project, PromoTask } from '@dramaclip/protocol';
import { PageFooter, PageHeader as PageKitHeader, PageShell } from '../../components/layout/PageKit';
import { selectableModeCards, useModeCards } from '../../components/modeMeta';
import { exportApi, projectApi, settingsApi } from '../../services/client';
import {
  dramaExportsPath,
  dramaFocusPath,
  dramaReviewPath,
  dramaTabFromFocus,
} from '../../app/routes';
import { rememberDrama } from '../../stores/lastDrama';
import { useUiStore } from '../../stores/ui';
import { layout, tokens } from '../../styles/theme';
import { ExportsCard } from './ExportsCard';
import { EpisodeScopeCard } from './EpisodeScopeCard';
import { ModePicker } from './ModePicker';
import { PlanPickList } from './PlanPickList';
import { PlanQueue } from './PlanQueue';
import { RawClipOptionsCard } from './RawClipOptionsCard';
import { avgCompletedBytes } from './produceView';
import {
  DEFAULT_RAW_CLIP_OPTIONS,
  normalizeRawClipOptions,
  type RawClipGeneration,
} from './rawClipOptions';
import { StyleSelectCard } from './StyleSelectCard';
import { useExportQueue } from './useExportQueue';
import { useFocusScroll } from './useFocusScroll';
import { usePlanBatch, type PlanEvidenceMode } from './usePlanBatch';
import { ProjectVoiceSection } from '../voices/ProjectVoiceField';
import { useAnalysisSettleRefresh } from '../jobs/useAnalysisSettleRefresh';
import { useGenerationScope } from './useGenerationScope';
import { useModeRecommendation } from './useModeRecommendation';
import './productionWorkspace.css';

/** 全选一次满配：三个目标（每目标 k 条，默认 1 → 每模式 3 条）；模式数走合并视图的软下架后可选面。 */
const ALL_PROMO_TASKS: PromoTask[] = ['pull_new', 'follow_next', 'retain'];
/** K 的兜底值：设置读不到/读脏时用，与服务端 narration.variants_per_mode 默认值同口径。 */
const DEFAULT_K = 3;
/** K 下拉的合法区间（ModePicker K_OPTIONS 1–8）；设置值越界就不采用。 */
const K_MIN = 1;
const K_MAX = 8;

function toggleMode(setModes: React.Dispatch<React.SetStateAction<NarrationMode[]>>, mode: NarrationMode): void {
  setModes((prev) => (prev.includes(mode) ? prev.filter((m) => m !== mode) : [...prev, mode]));
}

/** 目标多选的最小状态机：至少留一个（点掉最后一个是「取消提交」，不是「没有目标」）。 */
function togglePromoTask(prev: PromoTask[], task: PromoTask): PromoTask[] {
  return prev.includes(task)
    ? (prev.length > 1 ? prev.filter((item) => item !== task) : prev)
    : [...prev, task];
}

/** K 默认初值读设置页同键 narration.variants_per_mode（键与消费端同源）；
 * 读不到、读脏或越界（K 下拉只有 1–8）就保持兜底值，不硬塞。 */
function useKDefault(serviceState: string, setK: (k: number) => void): void {
  useEffect(() => {
    if (serviceState !== 'ready') return;
    void settingsApi
      .get()
      .then((values) => {
        const parsed = Number.parseInt(values['narration.variants_per_mode'] ?? '', 10);
        if (Number.isFinite(parsed) && parsed >= K_MIN && parsed <= K_MAX) setK(parsed);
      })
      .catch(() => undefined);
  }, [serviceState, setK]);
}

/** 实话读数（外部审查 P0-C）：把「今天能出几条」提前算给用户，而不是等失败。
 * Y = 选中模式数 × K；素材集数不进读数（素材多少不构成产品分支，业主裁决）。
 * LLM 三态：null（读取失败）按已配置口径展示，不误导。 */
function CapacityReadout({
  llmConfigured,
  modeCount,
  k,
}: {
  llmConfigured: boolean | null;
  modeCount: number;
  k: number;
}): ReactElement | null {
  // 只有纯原片剪辑是真正零 LLM 的（字幕金句流需要 LLM 挑金句，已于 2026-12-07 完全下线）
  const FREE_MODE_COUNT = 1;
  const selectableCount = useModeCards().filter((card) => !card.hidden).length;
  if (llmConfigured === null) return null;
  const available = llmConfigured ? selectableCount : FREE_MODE_COUNT;
  const planned = modeCount * k;
  const llmPart =
    !llmConfigured
      ? `未配置文案 LLM · 可用 ${String(FREE_MODE_COUNT)} 种免文案模式 · `
      : `已配置文案 LLM · 可用 ${String(available)} 种模式 · `;
  if (planned === 0) {
    return (
      <Alert type="info" showIcon title={`${llmPart}勾选预设后开始出方案`} />
    );
  }
  return (
    <Alert
      type="info"
      showIcon
      title={`${llmPart}当前勾选 ${String(modeCount)} 种 × 每种 ${String(k)} 条 = 本次将出 ${String(planned)} 条方案`}
    />
  );
}

/** LLM 配置状态：true=已配置 / false=确认未配置 / null=读取失败（未知）。
 * 三态缺一不可：把「读取失败」当「未配置」会让用户去白配 LLM（外部审查实锤）。 */
function useLlmConfigured(serviceState: string): boolean | null {
  const [configured, setConfigured] = useState<boolean | null>(null);
  useEffect(() => {
    if (serviceState !== 'ready') return;
    void settingsApi
      .get()
      .then((values) => {
        setConfigured(Boolean((values['llm.base_url'] ?? '').trim()));
      })
      .catch(() => {
        setConfigured(null);
      });
  }, [serviceState]);
  return configured;
}

/** ③ 区段容器：与 PageShell 同一节奏的纵向排布，focus 滚动的锚。
 *  显隐必须直接落到 display：元素上的 `hidden` 属性会被这里的内联 `display:flex`
 *  覆盖（作者内联样式优先于浏览器对 [hidden] 的 UA 默认 display:none），只写 hidden
 *  会让规划/审查/成片三个保活面板同屏堆叠。范式与 DramaShell.WorkspacePanel 一致。 */
function sectionStyle(active: boolean): CSSProperties {
  return {
    display: active ? 'flex' : 'none',
    flexDirection: 'column',
    gap: layout.page.gap,
  };
}

/** 页面装载：拉项目详情（名称/集数/源集封面）+ 登记当前项目与最近打开的剧。
 * 卸载时清当前项目，但 rememberDrama 不清——「最近剧库」是跨页面的。 */
function useProductionProject(projectId: string): {
  project: Project | null;
  episodes: Episode[];
  episodeCount: number;
  episodeCovers: Record<string, { cover: string | null; number: number }>;
} {
  const setCurrentProjectId = useUiStore((state) => state.setCurrentProjectId);
  const [project, setProject] = useState<Project | null>(null);
  const [episodes, setEpisodes] = useState<Episode[]>([]);
  const [episodeCount, setEpisodeCount] = useState(0);
  const [episodeCovers, setEpisodeCovers] = useState<
    Record<string, { cover: string | null; number: number }>
  >({});

  const reload = useCallback(async (): Promise<void> => {
    if (projectId === '') return;
    try {
      const detail = await projectApi.get(projectId);
      setProject(detail.project);
      setEpisodes(detail.episodes);
      setEpisodeCount(detail.episodes.length);
      setEpisodeCovers(
        Object.fromEntries(
          detail.episodes.map((episode) => [
            episode.id,
            { cover: episode.cover_path ?? null, number: episode.episode_number },
          ]),
        ),
      );
      rememberDrama(detail.project.id, detail.project.name);
    } catch {
      // 后台对账刷新失败时保留现有取材快照，不清空成「0 集不可选」；下次终态或重进再拉。
    }
  }, [projectId]);

  useEffect(() => {
    setCurrentProjectId(projectId === '' ? null : projectId);
    void reload();
    return () => {
      setCurrentProjectId(null);
    };
  }, [projectId, setCurrentProjectId, reload]);

  // 素材分析跑完后，保活的规划页取材范围也要从挂载旧快照刷新，不必手动重进剧。
  useAnalysisSettleRefresh(projectId, reload);

  return { project, episodes, episodeCount, episodeCovers };
}

type ProductionView = 'planning' | 'review' | 'exports';

function productionView(focus: string | null): ProductionView {
  const tab = dramaTabFromFocus(focus);
  if (tab === 'review') return 'review';
  if (tab === 'exports') return 'exports';
  return 'planning';
}

type PlanBatchApi = ReturnType<typeof usePlanBatch>;
type ProductionProjectFacts = ReturnType<typeof useProductionProject>;

/** 规划、审查、成片三个保活面板共享同一份批次与成片列表。 */
export function ProductionPage() {
  const { projectId = '' } = useParams();
  const [searchParams] = useSearchParams();
  const view = productionView(searchParams.get('focus'));
  const focusPlanId = searchParams.get('plan');
  const serviceState = useUiStore((state) => state.serviceState);
  const [exports, setExports] = useState<ExportJob[] | null>(null);
  const { episodes, episodeCount, episodeCovers } = useProductionProject(projectId);
  const { planningRef, exportRef } = useFocusScroll();
  const batch = usePlanBatch(projectId);
  const avgBytes = useMemo(() => avgCompletedBytes(exports), [exports]);

  const reloadExports = useCallback(async () => {
    setExports(await exportApi.list(projectId));
  }, [projectId]);

  useEffect(() => {
    if (serviceState !== 'ready') return;
    void reloadExports();
  }, [reloadExports, serviceState]);

  return (
    <PageShell>
      <PageHeader view={view} />
      <PlanningPanel
        active={view === 'planning'}
        projectId={projectId}
        episodes={episodes}
        batch={batch}
        planningRef={planningRef}
      />
      <ReviewPanel
        active={view === 'review'}
        projectId={projectId}
        batch={batch}
        episodeCount={episodeCount}
        episodeCovers={episodeCovers}
        avgBytes={avgBytes}
        reloadExports={reloadExports}
        focusPlanId={focusPlanId}
      />
      <ExportsPanel
        active={view === 'exports'}
        exports={exports}
        exportRef={exportRef}
        onRefresh={reloadExports}
      />
      <ProductionFooter
        projectId={projectId}
        view={view}
        planCount={batch.plans.length}
        exports={exports}
      />
    </PageShell>
  );
}

function PlanningPanel({
  active,
  projectId,
  episodes,
  batch,
  planningRef,
}: {
  active: boolean;
  projectId: string;
  episodes: Episode[];
  batch: PlanBatchApi;
  planningRef: RefObject<HTMLDivElement | null>;
}): ReactElement {
  const serviceState = useUiStore((state) => state.serviceState);
  const [modes, setModes] = useState<NarrationMode[]>([]);
  const [k, setK] = useState<number>(DEFAULT_K);
  const [promoTasks, setPromoTasks] = useState<PromoTask[]>(['pull_new']);
  const [rawOptions, setRawOptions] = useState<RawClipGeneration>(DEFAULT_RAW_CLIP_OPTIONS);
  // 规划面板「本次证据口径」：''=跟随全局设置；不随批次恢复，也不写回设置（临时覆盖）。
  const [evidenceMode, setEvidenceMode] = useState<PlanEvidenceMode>('');
  const modeCards = useModeCards();

  useKDefault(serviceState, setK);
  const llmConfigured = useLlmConfigured(serviceState);
  const { recommendation, recLoading, reroll: onRerollRecommendation } =
    useModeRecommendation(projectId, serviceState, setModes);
  const { scope, setScope, scopeError, requestEpisodeIds } = useGenerationScope(
    episodes,
    batch.spec,
  );
  const voiceNeeded = modes.some((mode) =>
    modeCards.find((card) => card.mode === mode)?.needs.includes('voice'),
  );

  useEffect(() => {
    if (batch.spec !== null) {
      setPromoTasks(batch.spec.promoTasks);
      setRawOptions(normalizeRawClipOptions(batch.spec.rawOptions));
    }
  }, [batch.spec]);

  const onGenerate = useCallback(
    (selectedModes: NarrationMode[], selectedK: number, tasks: PromoTask[]) => {
      if (scopeError !== '') return;
      setPromoTasks(tasks);
      void batch.run(
        selectedModes,
        selectedK,
        tasks,
        requestEpisodeIds,
        rawOptions,
        evidenceMode,
      );
    },
    [batch, rawOptions, requestEpisodeIds, scopeError, evidenceMode],
  );
  const planCount = batch.plans.length;

  return (
    <div
      ref={planningRef}
      id="drama-section-planning"
      hidden={!active}
      style={sectionStyle(active)}
    >
      <div className="dc-pr-plan">
        <div className="dc-pr-col">
          <StyleSelectCard />
          <EpisodeScopeCard
            episodes={episodes}
            scope={scope}
            disabled={batch.planning}
            continuousModeSelected={modes.includes('long_story')}
            onChange={setScope}
          />
          {modes.includes('raw_clip') && (
            <RawClipOptionsCard value={rawOptions} disabled={batch.planning} onChange={setRawOptions} />
          )}
          {voiceNeeded && <ProjectVoiceSection projectId={projectId} />}
        </div>

        <div className="dc-pr-col">
          <CapacityReadout llmConfigured={llmConfigured} modeCount={modes.length} k={k} />
          <ModePicker
            batch={batch}
            modes={modes}
            llmConfigured={llmConfigured}
            generateBlocked={scopeError !== ''}
            onGenerate={onGenerate}
            recommendation={recommendation}
            recLoading={recLoading}
            onReroll={onRerollRecommendation}
            k={k}
            promoTasks={promoTasks}
            evidenceMode={evidenceMode}
            onEvidenceModeChange={setEvidenceMode}
            onTogglePromoTask={(task) => {
              setPromoTasks((prev) => togglePromoTask(prev, task));
            }}
            onToggleMode={(mode) => {
              const adding = !modes.includes(mode);
              const def = modeCards.find((card) => card.mode === mode)?.promo_tasks ?? [];
              toggleMode(setModes, mode);
              // 勾选一张带「交付形态默认」的预设：并入预选（用户仍可临时改）
              if (adding && def.length > 0) {
                setPromoTasks((cur) => [...new Set([...cur, ...def])]);
              }
            }}
            onSelectAll={() => {
              setModes(selectableModeCards().map((card) => card.mode));
              setPromoTasks(ALL_PROMO_TASKS);
            }}
            onKChange={setK}
          />
        </div>

        <PlanningQueueAside batch={batch} planCount={planCount} projectId={projectId} />
      </div>
    </div>
  );
}

function PlanningQueueAside({
  batch,
  planCount,
  projectId,
}: {
  batch: PlanBatchApi;
  planCount: number;
  projectId: string;
}): ReactElement {
  const navigate = useNavigate();
  return (
    <aside className="dc-pr-col dc-pr-queue-col">
      {batch.planning ? (
        <PlanQueue batch={batch} spec={batch.spec} />
      ) : (
        <div className="dc-pr-queue-box">
          <h3>规划队列</h3>
          {planCount > 0 ? (
            <Alert
              type="success"
              showIcon
              title={`本批已生成 ${String(planCount)} 条方案，去审查文案、取材窗口和成片检查。`}
              action={(
                <Button
                  type="primary"
                  size="small"
                  onClick={() => {
                    void navigate(dramaReviewPath(projectId));
                  }}
                >
                  审查方案
                </Button>
              )}
            />
          ) : (
            <Alert
              type="info"
              showIcon
              title="还没有方案：选好模式、取材范围和每条模式数量后，点「生成方案」。"
            />
          )}
        </div>
      )}
      <div className="dc-pr-queue-box">
        <h3>生成前说明</h3>
        <p>规划阶段不自动配音；选中方案并生成成片时才合成，避免批量方案产生无效 TTS 费用。</p>
      </div>
    </aside>
  );
}

function ReviewPanel({
  active,
  projectId,
  batch,
  episodeCount,
  episodeCovers,
  avgBytes,
  reloadExports,
  focusPlanId,
}: {
  active: boolean;
  projectId: string;
  batch: PlanBatchApi;
  episodeCount: number;
  episodeCovers: ProductionProjectFacts['episodeCovers'];
  avgBytes: number | null;
  reloadExports: () => Promise<void>;
  focusPlanId: string | null;
}): ReactElement {
  const navigate = useNavigate();
  const queue = useExportQueue(reloadExports);

  return (
    <div id="drama-section-review" hidden={!active} style={sectionStyle(active)}>
      <PlanPickList
        batch={batch}
        queue={queue}
        episodeCount={episodeCount}
        avgBytes={avgBytes}
        episodeCovers={episodeCovers}
        focusPlanId={focusPlanId}
        onExportSubmitted={() => {
          void navigate(dramaExportsPath(projectId));
        }}
        onLocatePlan={(planId) => {
          void navigate(dramaReviewPath(projectId, planId));
        }}
      />
    </div>
  );
}

function ExportsPanel({
  active,
  exports,
  exportRef,
  onRefresh,
}: {
  active: boolean;
  exports: ExportJob[] | null;
  exportRef: RefObject<HTMLDivElement | null>;
  onRefresh: () => Promise<void>;
}): ReactElement {
  return (
    <div ref={exportRef} id="drama-section-export" hidden={!active} style={sectionStyle(active)}>
      <ExportsCard exports={exports} onRefresh={() => void onRefresh()} />
    </div>
  );
}

/** 向导底栏：只显示当前工作区的下一步，避免规划、审查和成片记录同屏堆叠。 */
function ProductionFooter({
  projectId,
  view,
  planCount,
  exports,
}: {
  projectId: string;
  view: ProductionView;
  planCount: number;
  exports: ExportJob[] | null;
}): ReactElement {
  const navigate = useNavigate();
  const doneCount = (exports ?? []).filter((job) => job.status === 'completed').length;

  if (view === 'planning') {
    return (
      <PageFooter
        pinned
        canProceed={planCount > 0}
        proceedHint={planCount > 0 ? `已有 ${String(planCount)} 条方案，进入审查后选择要生成成片的条目` : '生成至少一条方案后进入审查'}
        lockedHint="先生成方案"
        nextLabel="审查方案"
        onPrev={() => {
          void navigate(dramaFocusPath(projectId, 'analysis'));
        }}
        onNext={() => {
          void navigate(dramaReviewPath(projectId));
        }}
      />
    );
  }

  if (view === 'review') {
    const exportCount = exports?.length ?? 0;
    return (
      <PageFooter
        pinned
        canProceed
        nextVariant="default"
        proceedHint={
          exportCount > 0
            ? `本项目已有 ${String(exportCount)} 条成片任务，可进入成片记录查看进度与失败重试；新成片请在右侧生成。`
            : '在右侧勾选方案并生成成片，提交成功后会自动进入成片记录；也可先进入查看。'
        }
        nextLabel="成片记录"
        onPrev={() => {
          void navigate(dramaFocusPath(projectId, 'planning'));
        }}
        onNext={() => {
          void navigate(dramaExportsPath(projectId));
        }}
      />
    );
  }

  return (
    <PageFooter
      pinned
      canProceed
      proceedHint={
        doneCount > 0
          ? `已完成 ${String(doneCount)} 条成片 · 可在右上角前往成片库统一管理与发布`
          : '成片生成后会出现在这里；也可返回审查调整方案。'
      }
      onPrev={() => {
        void navigate(dramaReviewPath(projectId));
      }}
    />
  );
}

function PageHeader({ view }: { view: ProductionView }): ReactElement {
  const title = view === 'planning'
    ? '规划生成'
    : view === 'review'
      ? '审查方案'
      : '成片记录';
  const desc = view === 'planning'
    ? '选预设、取材范围和生成参数；方案生成后再逐条审查，避免批量无效配音。'
    : view === 'review'
      ? '确认文案、取材窗口和成本后生成成片；渲染进度在成片页查看。'
      : '本项目的渲染任务、失败重试和历史成片；跨项目管理请前往成片库。';
  return (
    <PageKitHeader
      title={title}
      desc={desc}
      actions={
        <Link to="/works" style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, color: tokens.colorPrimary }}>
          前往成片库 →
        </Link>
      }
    />
  );
}
