/** 剧空间第一屏（概览五块）：打开一部剧，先回答「这剧在做什么、缺什么、下一步点哪」。
 *
 * 挂载在 `DramaShell` 滚动容器最顶部（`id=drama-section-overview`），**不是第五盏阶段灯**
 * （方案 §13.2：加灯会污染工作台矩阵的四阶段比较）。只读聚合，LLM 只在梗概那一块出现。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import type { NarrationPlan, ProjectOverview } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { dramaFocusPath } from '../../app/routes';
import {
  completedExportCount,
  gapItems,
  genreView,
  overviewPrimaryAction,
  planSummary,
  progressLine,
  readyPlanCount,
  recentPlans,
  planModeLabel,
  topCast,
  unnamedCharacterCount,
} from './overviewView';
import { CastRow, LoglineRow, OverviewPlaceholder, StorylineRow } from './OverviewRows';
import { NamingEntry } from './NamingEntry';
import { useOverview } from './useOverview';
import { useOverviewMetrics } from './useOverviewMetrics';
import { overviewTodos, type OverviewTodo } from './overviewTodos';
import './overviewWorkspace.css';

/** 梗概/故事线候选的轻提示：服务端已把失败写进行内态，这里只按成败提示，不把失败说成「写好了」。 */
function overviewActions(
  overview: ReturnType<typeof useOverview>,
  message: ReturnType<typeof AntdApp.useApp>['message'],
) {
  const notify = (task: Promise<boolean>, ok: string, fail: string): void => {
    void task.then((ready) => {
      if (ready) message.success(ok);
      else message.error(fail);
    });
  };
  return {
    generate: (force: boolean): void => {
      notify(
        overview.generate(force),
        force ? '梗概已按当前分析重写' : '梗概写好了',
        '梗概没写成：可在下方梗概处查看原因后重试',
      );
    },
    genStorylines: (force: boolean): void => {
      notify(
        overview.generateStorylines(force),
        force ? '故事线候选已按当前分析重写' : '故事线候选已生成',
        '故事线候选没生成成功：可在故事线行内查看原因后重试',
      );
    },
  };
}

export function OverviewBlock({ projectId }: { projectId?: string }): ReactElement {
  const params = useParams();
  const id = projectId ?? params.projectId ?? '';
  const navigate = useNavigate();
  const { message } = AntdApp.useApp();
  const overview = useOverview(id);
  const metrics = useOverviewMetrics(id);
  const data = overview.data;

  if (data === null) {
    return (
      <section id="drama-section-overview" className="dc-ov">
        <PageSection title="概览">
          <OverviewPlaceholder
            error={overview.error}
            onRetry={() => {
              void overview.reload();
            }}
          />
        </PageSection>
      </section>
    );
  }

  const { generate, genStorylines } = overviewActions(overview, message);
  const action = overviewPrimaryAction(id, data.next_step);
  const goNext = (): void => {
    void navigate(action.path);
  };

  const stale = data.narrative.stale === true || data.bible?.stale === true;
  const unnamedCount = unnamedCharacterCount(data.bible?.payload?.characters);
  const gaps = gapItems(data);
  const total = data.project.episode_count;
  const done = data.project.analyzed_count ?? data.analyzed_numbers.length;
  const pct = total <= 0 ? 0 : Math.min(100, Math.round((done / total) * 100));
  const readyCount = readyPlanCount(metrics.plans);
  const exportCount = completedExportCount(metrics.exports);
  const plans = recentPlans(metrics.plans, 3);
  const todos = overviewTodos({ projectId: id, exports: metrics.exports, plans: metrics.plans });
  // 状态行只说两件事（集数覆盖、缺口数）；可审查/成片计数归指标条，不在 Hero 重复。
  const briefStatus =
    gaps.length > 0
      ? `${progressLine(data)} · ${String(gaps.length)} 项缺口待处理`
      : `${progressLine(data)} · 素材与档案状态正常`;

  return (
    <section id="drama-section-overview" className="dc-ov">
      <div className={`dc-hero${todos.length === 0 ? ' is-solo' : ''}`}>
        <div className="dc-card dc-hero-main">
          <h1 className="dc-hero-title">{data.project.name}</h1>
          <LoglineRow
            hero
            data={data}
            generating={overview.generating}
            onGenerate={() => {
              generate(data.narrative.state !== 'empty');
            }}
          />
          <p className="dc-hero-desc">{briefStatus}。</p>
          <div className="dc-hero-actions">
            <Button type="primary" title={data.next_step.reason} onClick={goNext}>
              {action.label}
            </Button>
            <Button onClick={() => void navigate(dramaFocusPath(id, 'planning'))}>
              规划生成
            </Button>
            {stale && <span className="dc-tag warn">分析变过，部分档案待更新</span>}
          </div>
        </div>

        {todos.length > 0 && (
          <NextStepsCard
            todos={todos}
            onOpen={(path) => {
              void navigate(path);
            }}
          />
        )}
      </div>

      <OverviewKpis
        done={done}
        total={total}
        pct={pct}
        readyCount={readyCount}
        exportCount={exportCount}
        gapCount={gaps.length}
      />

      <div className="dc-overview-grid">
        <div className="dc-card">
          <div className="dc-card-h">
            <h2>故事档案</h2>
            <span className="dc-hint">由已分析集自动沉淀</span>
            <GenreChip data={data} />
          </div>
          <div className="dc-card-b dc-story-stack">
            <CastRow cast={topCast(data.bible?.payload?.characters)} />
            <NamingEntry
              projectId={id}
              unnamedCount={unnamedCount}
              onSuggestionsSettled={() => {
                // 命名建议整批处理完：走与手动「生成故事线」同一入口和成败提示，
                // digest 未过期时后端直接返回缓存，不会重复调用模型。
                genStorylines(false);
              }}
            />
            <StorylineRow
              data={data}
              plans={metrics.plans}
              generating={overview.generatingStorylines}
              onGenerate={genStorylines}
            />
            <ProgressFootnote data={data} />
          </div>
        </div>

        <RecentPlans
          plans={plans}
          plansAvailable={metrics.plans !== null}
          onReview={() => void navigate(dramaFocusPath(id, 'review'))}
        />
      </div>
    </section>
  );
}

/** 题材：收成卡头小 chip（不再占故事档案一整行）；「未判定」照常说明第 1 集没分析。 */
function GenreChip({ data }: { data: ProjectOverview }) {
  const genre = genreView(data);
  return (
    <span className="dc-tag dc-genre-chip" title={genre.hint}>
      <span className="dc-hint">题材</span>
      <span>{genre.text}</span>
    </span>
  );
}

/** 进度与缺口：降级为故事档案卡底脚注（集数与缺口已在 Hero 状态行与指标条出现，
 *  这里只留「原文备注」给习惯看档案的人，不抢故事内容的主层级）。 */
function ProgressFootnote({ data }: { data: ProjectOverview }) {
  const gaps = gapItems(data);
  return (
    <div className="dc-story-foot">
      <span>{progressLine(data)}</span>
      {gaps.map((gap) => (
        <span key={gap.text} className={gap.tone === 'error' ? 'is-error' : undefined}>
          {gap.text}
        </span>
      ))}
    </div>
  );
}

function NextStepsCard({
  todos,
  onOpen,
}: {
  todos: readonly OverviewTodo[];
  onOpen: (path: string) => void;
}) {
  return (
    <div className="dc-card">
      <div className="dc-card-h">
        <h2>待处理</h2>
        <span className="dc-right dc-tag accent">{String(todos.length)} 项</span>
      </div>
      <div className="dc-card-b">
        {todos.map((todo) => (
          <button
            type="button"
            key={todo.key}
            className="dc-next-item dc-next-action"
            onClick={() => {
              onOpen(todo.path);
            }}
          >
            <span className={`dc-step-dot is-${todo.tone}`}>
              {todo.key === 'failed_exports' ? '片' : '审'}
            </span>
            <div>
              <strong>{todo.title}</strong>
              <p>{todo.detail}</p>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}

/** 指标条：四格合一卡（值 18px，不抢 Hero）；窄屏由 CSS 折 2×2。 */
function OverviewKpis({
  done,
  total,
  pct,
  readyCount,
  exportCount,
  gapCount,
}: {
  done: number;
  total: number;
  pct: number;
  readyCount: number | null;
  exportCount: number | null;
  gapCount: number;
}) {
  return (
    <div className="dc-card dc-kpi-strip">
      <div className="dc-kpi-cell">
        <div className="dc-label">分析覆盖</div>
        <div className="dc-value">
          {done}
          <small>/ {total} 集</small>
        </div>
        <div className="dc-progress" aria-hidden>
          <i style={{ width: `${String(pct)}%` }} />
        </div>
      </div>
      <div className="dc-kpi-cell" title="草稿、失败和生成中不计入">
        <div className="dc-label">可审查方案</div>
        <div className="dc-value">
          {readyCount ?? '—'}
          {readyCount !== null && <small>条</small>}
        </div>
      </div>
      <div className="dc-kpi-cell" title="仅统计渲染完成的导出任务">
        <div className="dc-label">成片完成</div>
        <div className="dc-value">
          {exportCount ?? '—'}
          {exportCount !== null && <small>条</small>}
        </div>
      </div>
      <div className="dc-kpi-cell" title="集数、梗概与档案缺口">
        <div className="dc-label">资料缺口</div>
        <div className="dc-value">
          {gapCount}
          <small>项</small>
        </div>
      </div>
    </div>
  );
}

function RecentPlans({
  plans,
  plansAvailable,
  onReview,
}: {
  plans: NarrationPlan[];
  plansAvailable: boolean;
  onReview: () => void;
}) {
  return (
    <div className="dc-card dc-recent">
      <div className="dc-card-h">
        <h2>最近方案</h2>
        <span className="dc-right">
          <Button size="small" type="text" onClick={onReview}>
            全部进入审查
          </Button>
        </span>
      </div>
      <div className="dc-card-b">
        {plans.length === 0 ? (
          <p className="dc-muted">
            {plansAvailable
              ? '还没有方案：去规划生成选择预设、取材范围和数量。'
              : '方案账暂时取不到；可到规划生成页继续操作。'}
          </p>
        ) : (
          plans.map((plan) => (
            <button key={plan.id} type="button" className="dc-plan-item" onClick={onReview}>
              <strong>{`${planModeLabel(plan)}${plan.angle ? ` · ${plan.angle}` : ''}`}</strong>
              <p>{planSummary(plan)}</p>
            </button>
          ))
        )}
      </div>
    </div>
  );
}
