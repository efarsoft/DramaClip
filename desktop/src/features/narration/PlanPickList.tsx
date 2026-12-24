/** 阶段·挑方案（规格 §6 的 ④）：只读方案卡 → 勾选 → 开始出片；卡头覆盖度行常驻（静默清单第 2 条），
 * 底栏成本预估一期口径（意见08）：条数 + 磁盘（估），耗时/LLM 没有实测口径就是「—」。 */
import { Alert, Button, Checkbox, Empty, Tooltip } from 'antd';
import { DownOutlined, RightOutlined } from '@ant-design/icons';
import { useEffect, useRef, useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import type { AutoBatchResult, ExportRejection, NarrationPlan } from '@dramaclip/protocol';
import { MODE_INFO, modeLabel } from '../../components/modeMeta';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import {
  recommendedIds,
  copyVerdict,
  planCardView,
  groupPlansByMode,
  selectionStateOf,
  type PlanModeGroup,
  type SelectionState,
} from './planCards';
import { PlanCard } from './PlanCard';
import { ReviewChecks, ReviewDetail } from './ReviewWorkspace';
import { coverageOf, estimateDisk, type Coverage } from './produceView';
import { rejectionCanLocate } from './exportRejections';
import { AutoBatchReport } from './AutoBatchReport';
import { AutoBatchGrantModal } from './AutoBatchGrantModal';
import { AutoBatchActionButton } from './AutoBatchActionButton';
import { useProduceActions } from './useProduceActions';
import './reviewWorkspace.css';
import type { ExportQueue } from './useExportQueue';
import type { PlanBatch } from './usePlanBatch';

const NO_METRIC_TIP = '暂无渲染侧实测口径——预估错了是噪音，不预估是诚实（意见08）';
const monoSpan: React.CSSProperties = { fontFamily: tokens.fontFamilyMono };

/** 分组排序沿用模式设置里的静态顺序；未知模式垫后（见 groupPlansByMode）。 */
const MODE_ORDER = MODE_INFO.map((item) => item.mode);

/** 勾选集合的纯翻转（选中→剔除，未选→追加）。 */
const toggleId = (ids: string[], id: string): string[] =>
  ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];

type EpisodeCoverMap = Record<string, { cover: string | null; number: number }>;

export function PlanPickList({
  batch,
  queue,
  projectId = '',
  episodeCount,
  avgBytes,
  episodeCovers = {},
  onExportSubmitted,
  focusPlanId = null,
  onLocatePlan,
}: {
  batch: PlanBatch;
  queue: ExportQueue;
  /** 当前项目 id；一键选优 RPC 必须带项目归属，由路由层传入。缺省时一键动作不提交。 */
  projectId?: string;
  /** 全剧集数（覆盖度行的分母）；拿不到传 0，覆盖度行缺席而不是显示 0/0。 */
  episodeCount: number;
  /** 本剧已完成成片的实测均值字节（磁盘预估系数）；null = 无实测口径。 */
  avgBytes: number | null;
  /** 源集封面（音画同步·降级态）：方案卡显示「取材第几集」的画面参考。 */
  episodeCovers?: EpisodeCoverMap;
  /** 至少一条方案成功进入渲染队列后的跳转回调；被拒/失败时不跳走。 */
  onExportSubmitted?: () => void;
  /** 从成片失败行深链定位的方案 id：加载后聚焦一次并展开其分组，不改变勾选。 */
  focusPlanId?: string | null;
  /** 提交被拒项点「查看方案」时回审查定位；由路由层带 plan 深链实现。 */
  onLocatePlan?: (planId: string) => void;
}) {
  const plans = batch.plans;
  const {
    picked, setPicked, recommended, activeId, collapsed, groups, selectableIds, allState,
    toggleAll, toggleGroup, pickClean, toggleCollapsed, toggleCard,
  } = usePlanPicking(plans, focusPlanId);

  // 勾选提交 / 一键选优 / 批量自动导出共用同一提交队列与成功跳转口径。
  const { quickIds, submitPicked, submitQuick, autoBatch: autoBatchAction } =
    useProduceActions(projectId, plans, picked, queue, onExportSubmitted);

  if (plans.length === 0) {
    return <NoPlansSection planning={batch.planning} />;
  }

  const coverage = coverageOf(plans, episodeCount);
  const disk = estimateDisk(picked.length, avgBytes);
  // 拒绝项保留 plan_id 与稳定原因码：可在审查页改的给「查看方案」，其余只陈述原因。
  const rejectionViews = toRejectionViews(plans, queue.rejected);
  // 选中的这几条里有几条念不通：卡面各写一行太散，出片前要一个合计（U4）
  const pickedPlans = plans.filter((plan) => picked.includes(plan.id));
  const dirtyPlans = pickedPlans.filter((plan) => copyVerdict(plan) === 'issue');
  const activePlan = plans.find((plan) => plan.id === activeId) ?? pickedPlans[0] ?? plans[0];
  const episodeNumbers = Object.fromEntries(
    Object.entries(episodeCovers).map(([episodeId, cover]) => [episodeId, cover.number]),
  );

  return (
    <PageSection
      title="审查方案并生成成片"
      dense
      extra={coverage === null ? undefined : <CoverageChip coverage={coverage} />}
    >
      <div className="dc-rv">
        <PickListColumn
          plans={plans}
          groups={groups}
          picked={picked}
          recommended={recommended}
          collapsed={collapsed}
          episodeCovers={episodeCovers}
          planning={batch.planning}
          allState={allState}
          selectableCount={selectableIds.length}
          onToggleAll={toggleAll}
          onRestoreRecommended={() => { setPicked(recommended); }}
          onPickClean={pickClean}
          onClear={() => { setPicked([]); }}
          onToggleGroup={toggleGroup}
          onToggleCollapsed={toggleCollapsed}
          onToggleCard={toggleCard}
          onReroll={(plan) => { void batch.rerollOne(plan); }}
        />

        <DetailColumn
          activePlan={activePlan}
          index={Math.max(0, plans.findIndex((plan) => plan.id === activePlan?.id))}
          episodeNumbers={episodeNumbers}
          planning={batch.planning}
          selected={activePlan !== undefined && picked.includes(activePlan.id)}
          selectable={activePlan !== undefined && planCardView(activePlan).pickable}
          onToggleSelect={() => {
            if (activePlan !== undefined) setPicked((prev) => toggleId(prev, activePlan.id));
          }}
          onReroll={() => { if (activePlan !== undefined) void batch.rerollOne(activePlan); }}
        />

        <ProduceSideColumn
          pickedCount={picked.length}
          total={plans.length}
          dirtyCount={dirtyPlans.length}
          pickedModes={pickedPlans.map((plan) => plan.narration_mode)}
          planning={batch.planning}
          onRerollDirty={() => { void batch.rerollMany(dirtyPlans); }}
          submitting={queue.submitting}
          diskGb={disk.diskGb}
          diskSource={disk.source}
          rejections={rejectionViews}
          error={queue.error}
          onLocatePlan={onLocatePlan}
          onProduce={() => { void submitPicked(); }}
          quickCount={quickIds.length}
          onQuickCut={() => { void submitQuick(); }}
          autoBatch={{
            count: quickIds.length,
            cap: autoBatchAction.cap,
            submitting: queue.submitting,
            report: queue.autoReport,
            plans,
            onCapChange: autoBatchAction.changeCap,
            onRequest: autoBatchAction.request,
            onCloseReport: queue.clearAutoReport,
            onLocatePlan,
          }}
        />
      </div>

      <AutoBatchGrantModal
        open={autoBatchAction.grantOpen}
        pendingCap={autoBatchAction.pendingCap}
        rememberGrant={autoBatchAction.rememberGrant}
        submitting={queue.submitting}
        onCapChange={autoBatchAction.setPendingCap}
        onRememberChange={autoBatchAction.setRememberGrant}
        onOk={() => { void autoBatchAction.confirm(); }}
        onCancel={autoBatchAction.cancel}
      />
    </PageSection>
  );
}

/** 自动批量导出的底栏控件与回执；状态与授权流程由 PlanPickList 持有。 */
interface AutoBatchControls {
  count: number;
  cap: number;
  submitting: boolean;
  report: AutoBatchResult | null;
  plans: NarrationPlan[];
  onCapChange: (value: number | null) => void;
  onRequest: () => void;
  onCloseReport: () => void;
  onLocatePlan?: (planId: string) => void;
}

/** 勾选/推荐/聚焦/分组折叠状态与批量动作；批次变化时勾选重置为默认推荐。 */
function usePlanPicking(plans: NarrationPlan[], focusPlanId?: string | null) {
  const [picked, setPicked] = useState<string[]>([]);
  const [recommended, setRecommended] = useState<string[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  /** 折叠的模式分组；缺省全部展开（key=mode）。 */
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  /** 深链定位只执行一次：轮询会反复刷新 plans 引用，不能因此抢用户当前焦点。 */
  const locatedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!focusPlanId || locatedRef.current === focusPlanId) return;
    const target = plans.find((plan) => plan.id === focusPlanId);
    // 方案可能还在按批次加载，找不到时不标记，等下一次 plans 到达再定位。
    if (target === undefined) return;
    locatedRef.current = focusPlanId;
    setActiveId(focusPlanId);
    setCollapsed((prev) => (prev[target.narration_mode] === true
      ? { ...prev, [target.narration_mode]: false }
      : prev));
  }, [focusPlanId, plans]);

  // 默认推荐：每模式勾 2 条（有评分取前两名，无分取批次前两个可出片）——不用盲选
  useEffect(() => {
    const ids = recommendedIds(plans);
    setRecommended(ids);
    setPicked(ids);
  }, [plans]);

  // 按解说模式分组 + 三态批量选择；不可出片的方案不进全选/组选候选。
  const groups = groupPlansByMode(plans, MODE_ORDER);
  const selectableIds = groups.flatMap((group) => group.selectableIds);
  const selectableSet = new Set(selectableIds);
  const allState = selectionStateOf(picked, selectableIds);

  const toggleAll = (): void => {
    setPicked((prev) => (allState === 'all'
      ? prev.filter((id) => !selectableSet.has(id))
      : Array.from(new Set([...prev, ...selectableIds]))));
  };

  const toggleGroup = (mode: string): void => {
    const group = groups.find((item) => item.mode === mode);
    if (group === undefined) return;
    const state = selectionStateOf(picked, group.selectableIds);
    const groupIds = new Set(group.selectableIds);
    setPicked((prev) => (state === 'all'
      ? prev.filter((id) => !groupIds.has(id))
      : Array.from(new Set([...prev, ...group.selectableIds]))));
  };

  /** 只保留「可出片且文案体检无结论项」的方案；体检有提示的不替用户勾选。 */
  const pickClean = (): void => {
    setPicked(
      plans
        .filter((plan) => selectableSet.has(plan.id) && copyVerdict(plan) === 'clean')
        .map((plan) => plan.id),
    );
  };

  const toggleCollapsed = (mode: string): void => {
    setCollapsed((prev) => ({ ...prev, [mode]: !prev[mode] }));
  };

  /** 左栏点卡片：同步聚焦中栏并翻转勾选。 */
  const toggleCard = (id: string): void => {
    setActiveId(id);
    setPicked((prev) => toggleId(prev, id));
  };

  return {
    picked, setPicked, recommended, activeId, collapsed, groups, selectableIds, allState,
    toggleAll, toggleGroup, pickClean, toggleCollapsed, toggleCard,
  };
}

/** 左栏：标题 + 批量工具条 + 可折叠模式分组卡片。 */
function PickListColumn({
  plans,
  groups,
  picked,
  recommended,
  collapsed,
  episodeCovers,
  planning,
  allState,
  selectableCount,
  onToggleAll,
  onRestoreRecommended,
  onPickClean,
  onClear,
  onToggleGroup,
  onToggleCollapsed,
  onToggleCard,
  onReroll,
}: {
  plans: NarrationPlan[];
  groups: PlanModeGroup[];
  picked: string[];
  recommended: string[];
  collapsed: Record<string, boolean>;
  episodeCovers: EpisodeCoverMap;
  planning: boolean;
  allState: SelectionState;
  selectableCount: number;
  onToggleAll: () => void;
  onRestoreRecommended: () => void;
  onPickClean: () => void;
  onClear: () => void;
  onToggleGroup: (mode: string) => void;
  onToggleCollapsed: (mode: string) => void;
  onToggleCard: (id: string) => void;
  onReroll: (plan: NarrationPlan) => void;
}): React.ReactElement {
  return (
    <aside className="dc-rv-col dc-rv-list">
      <div className="dc-rv-list-head">
        <div>
          <h3>本批方案</h3>
          <p><b>{String(plans.length)}</b> 条候选 · 勾选后进入生成队列</p>
        </div>
      </div>

      <BulkToolbar
        pickedCount={picked.length}
        selectableCount={selectableCount}
        allState={allState}
        onToggleAll={onToggleAll}
        onRestoreRecommended={onRestoreRecommended}
        onPickClean={onPickClean}
        onClear={onClear}
      />

      <div className="dc-rv-scroll">
        <div className="dc-pr-groups">
          {groups.map((group) => (
            <ModeGroupSection
              key={group.mode}
              group={group}
              picked={picked}
              recommended={recommended}
              collapsed={collapsed[group.mode] === true}
              episodeCovers={episodeCovers}
              planning={planning}
              onToggleGroup={() => { onToggleGroup(group.mode); }}
              onToggleCollapsed={() => { onToggleCollapsed(group.mode); }}
              onToggleCard={onToggleCard}
              onReroll={onReroll}
            />
          ))}
        </div>
      </div>
    </aside>
  );
}

/** 全选三态 + 计数 + 三个快捷选择动作。 */
function BulkToolbar({
  pickedCount,
  selectableCount,
  allState,
  onToggleAll,
  onRestoreRecommended,
  onPickClean,
  onClear,
}: {
  pickedCount: number;
  selectableCount: number;
  allState: SelectionState;
  onToggleAll: () => void;
  onRestoreRecommended: () => void;
  onPickClean: () => void;
  onClear: () => void;
}): React.ReactElement {
  return (
    <div className="dc-pr-bulk">
      <Checkbox
        checked={allState === 'all'}
        indeterminate={allState === 'some'}
        disabled={selectableCount === 0}
        onChange={onToggleAll}
        aria-label="全选可生成方案"
      >
        全选
      </Checkbox>
      <span className="dc-pr-bulk-count">
        {`已选 ${String(pickedCount)} / 可生成 ${String(selectableCount)}`}
      </span>
      <span className="dc-pr-bulk-spacer" />
      <Button type="link" size="small" onClick={onRestoreRecommended}>
        恢复推荐
      </Button>
      <Button type="link" size="small" onClick={onPickClean}>
        只选通过
      </Button>
      <Button type="link" size="small" onClick={onClear}>
        清空
      </Button>
    </div>
  );
}

/** 单个解说模式分组：组级三态勾选、折叠、待改计数与组内紧凑卡。 */
function ModeGroupSection({
  group,
  picked,
  recommended,
  collapsed,
  episodeCovers,
  planning,
  onToggleGroup,
  onToggleCollapsed,
  onToggleCard,
  onReroll,
}: {
  group: PlanModeGroup;
  picked: string[];
  recommended: string[];
  collapsed: boolean;
  episodeCovers: EpisodeCoverMap;
  planning: boolean;
  onToggleGroup: () => void;
  onToggleCollapsed: () => void;
  onToggleCard: (id: string) => void;
  onReroll: (plan: NarrationPlan) => void;
}): React.ReactElement {
  const state = selectionStateOf(picked, group.selectableIds);
  const selectedInGroup = group.selectableIds.filter((id) => picked.includes(id)).length;
  return (
    <section className="dc-pr-group">
      <header className="dc-pr-group-head">
        <Checkbox
          checked={state === 'all'}
          indeterminate={state === 'some'}
          disabled={group.selectableIds.length === 0}
          onChange={onToggleGroup}
          aria-label={`全选${modeLabel(group.mode)}分组`}
        />
        <button
          type="button"
          className="dc-pr-group-toggle"
          onClick={onToggleCollapsed}
          aria-expanded={!collapsed}
        >
          {collapsed ? <RightOutlined className="dc-pr-chevron" /> : <DownOutlined className="dc-pr-chevron" />}
          <span className="dc-pr-group-name">{modeLabel(group.mode)}</span>
          <span className="dc-pr-group-count">
            {`${String(selectedInGroup)}/${String(group.selectableIds.length)}`}
          </span>
          {group.issueCount > 0 && (
            <span className="dc-pr-group-issue">{`${String(group.issueCount)} 条待改`}</span>
          )}
        </button>
      </header>
      {!collapsed && (
        <div
          className="dc-rv-card-grid dc-pr-cards"
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(min(280px, 100%), 1fr))',
            gap: tokens.spaceMd,
          }}
        >
          {group.plans.map((plan) => (
            <PlanCard
              key={plan.id}
              plan={plan}
              compact
              episodeCovers={episodeCovers}
              recommended={recommended.includes(plan.id)}
              checked={picked.includes(plan.id)}
              onToggle={() => { onToggleCard(plan.id); }}
              onReroll={() => { onReroll(plan); }}
              rerolling={planning}
            />
          ))}
        </div>
      )}
    </section>
  );
}

/** 中栏：当前聚焦方案的体检、取材与文案操作；无方案时不占位。 */
function DetailColumn({
  activePlan,
  index,
  episodeNumbers,
  planning,
  selected,
  selectable,
  onToggleSelect,
  onReroll,
}: {
  activePlan: NarrationPlan | undefined;
  index: number;
  episodeNumbers: Record<string, number>;
  planning: boolean;
  selected: boolean;
  selectable: boolean;
  onToggleSelect: () => void;
  onReroll: () => void;
}): React.ReactElement | null {
  if (activePlan === undefined) return null;
  return (
    <ReviewDetail
      plan={activePlan}
      index={index}
      episodeNumbers={episodeNumbers}
      rerolling={planning}
      selected={selected}
      selectable={selectable}
      onToggleSelect={onToggleSelect}
      onReroll={onReroll}
    />
  );
}

/** 底栏一条被拒方案的展示模型：label 是可读模式名，planId 用于回审查定位。 */
interface RejectionView {
  planId: string;
  label: string;
  reason: string;
  canLocate: boolean;
}

/** 右栏：生成前检查 + 成本/提交条。 */
function ProduceSideColumn({
  pickedCount,
  total,
  dirtyCount,
  pickedModes,
  planning,
  onRerollDirty,
  submitting,
  diskGb,
  diskSource,
  rejections,
  error,
  onLocatePlan,
  onProduce,
  quickCount,
  onQuickCut,
  autoBatch,
}: {
  pickedCount: number;
  total: number;
  dirtyCount: number;
  pickedModes: NarrationPlan['narration_mode'][];
  planning: boolean;
  onRerollDirty: () => void;
  submitting: boolean;
  diskGb: string | null;
  diskSource: string;
  rejections: RejectionView[];
  error: string;
  onLocatePlan?: (planId: string) => void;
  onProduce: () => void;
  /** 一键选优可用候选数（过前端门禁的方案）；0 时按钮禁用。 */
  quickCount: number;
  onQuickCut: () => void;
  autoBatch: AutoBatchControls;
}): React.ReactElement {
  return (
    <aside className="dc-rv-col">
      <ReviewChecks
        selectedCount={pickedCount}
        dirtyCount={dirtyCount}
        selectedModes={pickedModes}
      />
      <div className="dc-rv-action">
        <ProduceBar
          count={pickedCount}
          total={total}
          dirtyCount={dirtyCount}
          planning={planning}
          onRerollDirty={onRerollDirty}
          submitting={submitting}
          diskGb={diskGb}
          diskSource={diskSource}
          rejections={rejections}
          error={error}
          onLocatePlan={onLocatePlan}
          onProduce={onProduce}
          quickCount={quickCount}
          onQuickCut={onQuickCut}
          autoBatch={autoBatch}
        />
      </div>
    </aside>
  );
}

/** 还没有方案：区分「正在产出」与「还没点生成」两种空，不混成一句话。 */
function NoPlansSection({ planning }: { planning: boolean }): React.ReactElement {
  return (
    <PageSection title="审查方案并生成成片" dense>
      <Empty
        description={planning ? '方案正在一条条产出' : '还没有可审查的方案；回到规划生成选择预设并生成'}
        styles={{ image: { height: 60 } }}
      />
    </PageSection>
  );
}

/** 覆盖度行（常驻卡头）：n = 本批方案取材集合并计数（同一集只算一次），m = 全剧集数——数字单独 mono span。 */
function CoverageChip({ coverage }: { coverage: Coverage }): React.ReactElement {
  return (
    <span
      style={{
        ...mixins.chip(),
        background: tokens.successSoft,
        color: tokens.colorSuccess,
        flexShrink: 0,
      }}
    >
      本次规划覆盖 <span style={monoSpan}>{`${String(coverage.covered)}/${String(coverage.total)}`}</span> 集
    </span>
  );
}

/** 底栏（图4）：成本预估四芯片 + 唯一 primary「开始出片」；被拒与失败原文照旧上屏。 */
function ProduceBar({
  count,
  total,
  dirtyCount,
  planning,
  onRerollDirty,
  submitting,
  diskGb,
  diskSource,
  rejections,
  error,
  onLocatePlan,
  onProduce,
  quickCount,
  onQuickCut,
  autoBatch,
}: {
  count: number;
  total: number;
  /** 选中的方案里文案体检不过的条数（聚合行 + 只重掷入口）。 */
  dirtyCount: number;
  planning: boolean;
  onRerollDirty: () => void;
  submitting: boolean;
  diskGb: string | null;
  diskSource: string;
  rejections: RejectionView[];
  error: string;
  onLocatePlan?: (planId: string) => void;
  onProduce: () => void;
  quickCount: number;
  onQuickCut: () => void;
  autoBatch: AutoBatchControls;
}) {
  const clean = count - dirtyCount;
  const [advancedOpen, setAdvancedOpen] = useState(false);
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', marginTop: tokens.spaceLg, gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          已选 {String(count)} / {String(total)} 条方案
        </span>
        {count === 0 && (
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.colorWarning }}>
            先勾选至少一条方案
          </span>
        )}
        {count > 0 && (
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: dirtyCount > 0 ? tokens.colorWarning : tokens.textSecondary }}>
            {dirtyCount > 0
              ? `文案体检 ${String(clean)} 条通过 · ${String(dirtyCount)} 条要改`
              : `文案体检 ${String(clean)} 条通过`}
          </span>
        )}
        {dirtyCount > 0 && (
          <Button size="small" loading={planning} onClick={onRerollDirty}>
            只重掷这 {String(dirtyCount)} 条
          </Button>
        )}
        <EstimateChips count={count} diskGb={diskGb} diskSource={diskSource} />
        <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <Button
            type="text"
            size="small"
            aria-expanded={advancedOpen}
            onClick={() => { setAdvancedOpen((open) => !open); }}
          >
            {`批量与样片${autoBatch.count > 0 ? `（${String(autoBatch.count)}）` : ''}`}
            {advancedOpen
              ? <DownOutlined style={{ marginLeft: 4 }} />
              : <RightOutlined style={{ marginLeft: 4 }} />}
          </Button>
          <Button type="primary" disabled={count === 0} loading={submitting} onClick={onProduce}>
            生成成片
          </Button>
        </span>
      </div>
      {advancedOpen && (
        <AdvancedExportPanel
          quickCount={quickCount}
          submitting={submitting}
          onQuickCut={onQuickCut}
          autoBatch={autoBatch}
        />
      )}
      <RejectionAlert rejections={rejections} onLocatePlan={onLocatePlan} />
      {autoBatch.report && (
        <AutoBatchReport
          report={autoBatch.report}
          plans={autoBatch.plans}
          onLocatePlan={autoBatch.onLocatePlan}
          onClose={autoBatch.onCloseReport}
        />
      )}
      {error !== '' && <Alert style={{ marginTop: tokens.spaceMd }} type="error" showIcon title={error} />}
    </>
  );
}

/** 收进「批量与样片」展开区的次级动作：一键试片与按预算批量自动导出。 */
function AdvancedExportPanel({
  quickCount,
  submitting,
  onQuickCut,
  autoBatch,
}: {
  quickCount: number;
  submitting: boolean;
  onQuickCut: () => void;
  autoBatch: AutoBatchControls;
}): React.ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'flex-start',
        gap: 8,
        marginTop: tokens.spaceMd,
      }}
    >
      <Tooltip title="不用逐条勾选：自动挑一条当前可出片的方案直接排队；同一方案已有导出在跑时不会重复提交。">
        <Button disabled={quickCount === 0} loading={submitting} onClick={onQuickCut}>
          一键出样片
        </Button>
      </Tooltip>
      <AutoBatchActionButton
        count={autoBatch.count}
        cap={autoBatch.cap}
        submitting={submitting}
        onCapChange={autoBatch.onCapChange}
        onRequest={autoBatch.onRequest}
      />
    </div>
  );
}

/** 未进入出片队列的方案分组；可定位的内容类拒绝给「查看方案」深链。 */
function RejectionAlert({
  rejections,
  onLocatePlan,
}: {
  rejections: RejectionView[];
  onLocatePlan?: (planId: string) => void;
}): React.ReactElement | null {
  if (rejections.length === 0) return null;
  return (
    <Alert
      style={{ marginTop: tokens.spaceMd, alignItems: 'flex-start' }}
      type="warning"
      showIcon
      title={
        <div>
          <div>{`未进入出片队列 ${String(rejections.length)} 条`}</div>
          {rejections.map((item) => (
            <div
              key={item.planId}
              style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}
            >
              <span style={{ flex: 1 }}>
                {item.label ? `${item.label}—` : ''}{item.reason}
              </span>
              {item.canLocate && onLocatePlan && (
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0, flexShrink: 0 }}
                  onClick={() => { onLocatePlan(item.planId); }}
                >
                  查看方案
                </Button>
              )}
            </div>
          ))}
        </div>
      }
    />
  );
}

/** 成本预估行：成片条数 + 实测磁盘；耗时/LLM 无实测口径时诚实显示「—」。 */
function EstimateChips({
  count,
  diskGb,
  diskSource,
}: {
  count: number;
  diskGb: string | null;
  diskSource: string;
}): React.ReactElement {
  return (
    <>
      <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
        成本预估
      </span>
      <CostChip label="成片" value={`${String(count)} 条`} dim={false} tooltip="" />
      <CostChip label="磁盘" value={diskGb ?? '—'} dim={diskGb === null} tooltip={diskSource} />
      <CostChip label="耗时" value="—" dim tooltip={NO_METRIC_TIP} />
      <CostChip label="LLM 成稿" value="—" dim tooltip={NO_METRIC_TIP} />
    </>
  );
}

function CostChip({ label, value, dim, tooltip }: { label: string; value: string; dim: boolean; tooltip: string }) {
  const chip = (
    <span
      style={{
        ...mixins.chip(),
        color: dim ? tokens.textTertiary : tokens.textSecondary,
        flexShrink: 0,
      }}
    >
      {label} <span style={monoSpan}>{value}</span>
    </span>
  );
  return tooltip === '' ? chip : <Tooltip title={tooltip}>{chip}</Tooltip>;
}

/** 被拒的是哪条方案，界面上只有模式名可读——id 对用户没有意义。 */
function planMode(plans: NarrationPlan[], planId: string): string {
  return plans.find((plan) => plan.id === planId)?.narration_mode ?? '';
}

/** 提交拒绝项 → 底栏视图模型：可回审查定位与否由稳定原因码决定。 */
function toRejectionViews(
  plans: NarrationPlan[],
  rejected: readonly ExportRejection[],
): RejectionView[] {
  return rejected.map((item) => ({
    planId: item.plan_id,
    label: modeLabel(planMode(plans, item.plan_id)),
    reason: item.reason,
    canLocate: rejectionCanLocate(item.reason_code),
  }));
}
