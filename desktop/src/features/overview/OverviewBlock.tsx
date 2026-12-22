/** 剧空间第一屏（概览五块）：打开一部剧，先回答「这剧在做什么、缺什么、下一步点哪」。
 *
 * 挂载在 `DramaShell` 滚动容器最顶部（`id=drama-section-overview`），**不是第五盏阶段灯**
 * （方案 §13.2：加灯会污染工作台矩阵的四阶段比较）。只读聚合，LLM 只在梗概那一块出现。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import type { NarrationPlan } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { dramaFocusPath } from '../../app/routes';
import {
  completedExportCount,
  gapItems,
  overviewPrimaryAction,
  planSummary,
  progressLine,
  readyPlanCount,
  recentPlans,
  planModeLabel,
  topCast,
} from './overviewView';
import {
  CastRow,
  GenreRow,
  LoglineRow,
  OverviewPlaceholder,
  ProgressRow,
} from './OverviewRows';
import { useOverview } from './useOverview';
import { useOverviewMetrics } from './useOverviewMetrics';
import { overviewTodos, type OverviewTodo } from './overviewTodos';
import './overviewWorkspace.css';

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

  const generate = (force: boolean): void => {
    // hook 已把失败落到梗概行内态并吞掉 rejection；这里只按成败给轻提示，
    // 不能再像旧实现那样 Promise 一落定就弹「梗概写好了」。
    void overview.generate(force).then((ready) => {
      if (ready) {
        message.success(force ? '梗概已按当前分析重写' : '梗概写好了');
        return;
      }
      message.error('梗概没写成：可在下方梗概处查看原因后重试');
    });
  };

  const action = overviewPrimaryAction(id, data.next_step);
  const goNext = (): void => {
    void navigate(action.path);
  };

  const stale = data.narrative.stale === true || data.bible?.stale === true;
  const gaps = gapItems(data);
  const total = data.project.episode_count;
  const done = data.project.analyzed_count ?? data.analyzed_numbers.length;
  const pct = total <= 0 ? 0 : Math.min(100, Math.round((done / total) * 100));
  const readyCount = readyPlanCount(metrics.plans);
  const exportCount = completedExportCount(metrics.exports);
  const plans = recentPlans(metrics.plans);
  const todos = overviewTodos({ projectId: id, exports: metrics.exports, plans: metrics.plans });

  const summaryParts = [
    progressLine(data),
    readyCount === null ? null : `${String(readyCount)} 条方案可审查`,
    exportCount === null ? null : `${String(exportCount)} 条成片已完成`,
    gaps.length > 0 ? `${String(gaps.length)} 项缺口待处理` : '素材与档案状态正常',
  ].filter((part): part is string => part !== null);

  return (
    <section id="drama-section-overview" className="dc-ov">
      <div className="dc-hero">
        <div className="dc-card dc-hero-main">
          <h1 className="dc-hero-title">{data.project.name}</h1>
          <p className="dc-hero-desc">{summaryParts.join(' · ')}。</p>
          <div className="dc-hero-actions">
            <Button type="primary" onClick={goNext}>
              {action.label}
            </Button>
            <Button onClick={() => void navigate(dramaFocusPath(id, 'planning'))}>
              规划生成
            </Button>
            {stale && <span className="dc-tag warn">分析变过，部分档案待更新</span>}
          </div>
        </div>

        <NextStepsCard
          reason={data.next_step.reason}
          todos={todos}
          onOpen={(path) => {
            void navigate(path);
          }}
        />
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
            <span className="dc-hint">由已分析集自动沉淀，可在素材分析中核对</span>
          </div>
          <div className="dc-card-b dc-story-stack">
            <LoglineRow
              data={data}
              generating={overview.generating}
              onGenerate={() => {
                generate(data.narrative.state !== 'empty');
              }}
            />
            <CastRow cast={topCast(data.bible?.payload?.characters)} />
            <GenreRow data={data} />
            <ProgressRow data={data} />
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

function NextStepsCard({
  reason,
  todos,
  onOpen,
}: {
  reason: string;
  todos: readonly OverviewTodo[];
  onOpen: (path: string) => void;
}) {
  return (
    <div className="dc-card">
      <div className="dc-card-h">
        <h2>下一步</h2>
        <span className="dc-right dc-tag accent">智能推荐</span>
      </div>
      <div className="dc-card-b">
        <div className="dc-next-item">
          <span className="dc-step-dot">→</span>
          <div>
            <p>{reason}</p>
          </div>
        </div>
        {todos.length > 0 && <div className="dc-todo-label">待处理</div>}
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
    <div className="dc-kpis">
      <div className="dc-card dc-kpi">
        <div className="dc-label">分析覆盖</div>
        <div className="dc-value">
          {done}
          <small>/ {total} 集</small>
        </div>
        <div className="dc-progress" aria-hidden>
          <i style={{ width: `${String(pct)}%` }} />
        </div>
      </div>
      <div className="dc-card dc-kpi">
        <div className="dc-label">可审查方案</div>
        <div className="dc-value">
          {readyCount ?? '—'}
          {readyCount !== null && <small>条 ready</small>}
        </div>
        <div className="dc-muted">草稿、失败和生成中不计入</div>
      </div>
      <div className="dc-card dc-kpi">
        <div className="dc-label">成片完成</div>
        <div className="dc-value">
          {exportCount ?? '—'}
          {exportCount !== null && <small>条</small>}
        </div>
        <div className="dc-muted">仅统计渲染完成的导出任务</div>
      </div>
      <div className="dc-card dc-kpi">
        <div className="dc-label">资料缺口</div>
        <div className="dc-value">
          {gapCount}
          <small>项</small>
        </div>
        <div className="dc-muted">{gapCount === 0 ? '集数、梗概与档案无已知欠账' : '在下一步和故事档案中查看'}</div>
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
    <div className="dc-card">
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
