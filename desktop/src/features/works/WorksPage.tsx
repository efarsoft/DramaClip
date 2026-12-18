/** 成片库：剧 Tabs（按项目创建倒序）+ 自检计数筛选 + 列表/海报双视图。
 *  正常质检收敛为一枚汇总胶囊，异常行进列表状态条；明细进快速抽屉，完整录入在详情页。
 *  批量三件（打开文件夹/复制到/删除入回收）+ 72h 回填引导 + 历史成片补测保留。
 *  失败态纪律（意见01）：取不到 ≠ 一直在取——原文上屏 + 真重试，旧数据在手时横幅压顶。 */
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Button, Card, Empty } from 'antd';
import { BarChartOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import type { WorkItem } from '@dramaclip/protocol';
import { dramaProducePath } from '../../app/routes';
import { tokens } from '../../styles/theme';
import { PageHeader, PageSection, PageShell } from '../../components/layout/PageKit';
import { BatchBar } from './BatchBar';
import { PreviewModal } from './PreviewModal';
import { PublishReportDrawer } from './PublishReportDrawer';
import { WorkCard } from './WorkCard';
import { DramaTabs } from './DramaTabs';
import { WorksToolbar, type WorksViewMode } from './WorksToolbar';
import { WorksListView } from './WorksListView';
import { WorkDetailDrawer } from './WorkDetailDrawer';
import { useWorksBatch } from './useWorksBatch';
import { useWorksLoad, useWorksPageActions } from './useWorksData';
import {
  backfillCoverage,
  countByState,
  dramaTabs,
  formatSize,
  formatTotalGb,
  groupWorks,
  searchWorks,
  sortWorks,
  workStateKey,
  WORKS_FILTERS,
  type WorksFilterKey,
  type WorksSortKey,
} from './worksView';

/** 成片库页（导航「成片库」）。 */
export function WorksPage(): React.ReactElement {
  const navigate = useNavigate();
  const [project, setProject] = useState<string>('all');
  const [filter, setFilter] = useState<WorksFilterKey>('all');
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<WorksSortKey>('recent');
  const [view, setView] = useState<WorksViewMode>('list');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [preview, setPreview] = useState<WorkItem | null>(null);
  const [reportOpen, setReportOpen] = useState(false);

  const { works, error, covers, createdAtById, load } = useWorksLoad();
  const { onSelfcheck, onFolder } = useWorksPageActions();
  const batch = useWorksBatch(works ?? [], () => {
    void load();
  });

  const allWorks = useMemo(() => works ?? [], [works]);
  const tabs = useMemo(() => dramaTabs(allWorks, createdAtById), [allWorks, createdAtById]);
  const coverage = useMemo(() => backfillCoverage(allWorks, Date.now()), [allWorks]);

  // 当前剧范围（计数与 Tabs 口径）；筛选/搜索/排序只作用于列表，不改变 chips 计数。
  const scopedWorks = useMemo(
    () => (project === 'all' ? allWorks : allWorks.filter((w) => w.project_id === project)),
    [allWorks, project],
  );
  const counts = useMemo(() => countByState(scopedWorks), [scopedWorks]);

  const visibleWorks = useMemo(() => {
    let list = scopedWorks;
    if (filter !== 'all') list = list.filter((w) => workStateKey(w) === filter);
    list = searchWorks(list, query);
    return sortWorks(list, sort);
  }, [scopedWorks, filter, query, sort]);

  const groups = useMemo(
    () => groupWorks(visibleWorks, createdAtById),
    [visibleWorks, createdAtById],
  );

  const detailWork = detailId === null ? null : allWorks.find((w) => w.id === detailId) ?? null;
  const activeDramaName = project === 'all' ? null : tabs.find((t) => t.projectId === project)?.name ?? null;

  const openFull = (work: WorkItem): void => { void navigate(`/works/${work.id}`); };
  const jumpPlan = (work: WorkItem): void => { void navigate(dramaProducePath(work.project_id)); };

  return (
    <PageShell>
      <WorksHeader
        count={scopedWorks.length}
        dramaName={activeDramaName}
        onReport={() => { setReportOpen(true); }}
        onSelfcheck={onSelfcheck}
      />

      <DramaTabs
        tabs={tabs}
        active={project}
        allCount={allWorks.length}
        allFailed={countByState(allWorks).failed}
        onChange={(id) => {
          setProject(id);
          setFilter('all');
          setQuery('');
        }}
      />

      <WorksToolbar
        counts={counts}
        filter={filter}
        onFilterChange={setFilter}
        query={query}
        onQueryChange={setQuery}
        sort={sort}
        onSortChange={setSort}
        view={view}
        onViewChange={setView}
        searchPlaceholder={activeDramaName ? '搜索本剧标题 / 模式' : undefined}
      />

      <FailureBanner error={error} stale={works !== null} onRetry={load} />
      <BackfillBanner
        count={coverage.pending.length}
        oldestId={coverage.pending[0]?.id}
        onGo={() => {
          const target = coverage.pending[0];
          if (target !== undefined) void navigate(`/works/${target.id}`);
        }}
      />

      <WorksBody
        loading={works === null}
        error={error}
        hasAnyWork={allWorks.length > 0}
        visibleCount={visibleWorks.length}
        filter={filter}
        query={query}
        view={view}
        groups={groups}
        showGroupHead={project === 'all'}
        covers={covers}
        selectedIds={batch.selectedIds}
        onToggle={batch.toggle}
        onOpenDetail={(w) => { setDetailId(w.id); }}
        onOpenFull={openFull}
        onPreview={setPreview}
        onJumpPlan={jumpPlan}
        onFolder={onFolder}
      />

      <WorksOverlays
        batch={batch}
        detailWork={detailWork}
        onCloseDetail={() => { setDetailId(null); }}
        preview={preview}
        onClosePreview={() => { setPreview(null); }}
        reportOpen={reportOpen}
        onCloseReport={() => { setReportOpen(false); }}
        filledCount={coverage.filled}
        pendingCount={coverage.pending.length}
        onPreview={setPreview}
        onFolder={onFolder}
        onJumpPlan={jumpPlan}
        onOpenFull={openFull}
      />
    </PageShell>
  );
}

/** 批量操作条 + 质检抽屉 + 预览/数据报告浮层：集中挂在列表之后，主页面只负责状态编排。 */
function WorksOverlays({
  batch,
  detailWork,
  onCloseDetail,
  preview,
  onClosePreview,
  reportOpen,
  onCloseReport,
  filledCount,
  pendingCount,
  onPreview,
  onFolder,
  onJumpPlan,
  onOpenFull,
}: {
  batch: ReturnType<typeof useWorksBatch>;
  detailWork: WorkItem | null;
  onCloseDetail: () => void;
  preview: WorkItem | null;
  onClosePreview: () => void;
  reportOpen: boolean;
  onCloseReport: () => void;
  filledCount: number;
  pendingCount: number;
  onPreview: (work: WorkItem) => void;
  onFolder: (work: WorkItem) => void;
  onJumpPlan: (work: WorkItem) => void;
  onOpenFull: (work: WorkItem) => void;
}): React.ReactElement {
  return (
    <>
      <BatchBar
        selected={batch.selected}
        actions={{
          onOpenFolders: () => { void batch.openFolders(); },
          onCopyTo: () => { void batch.copyTo(); },
          onDelete: batch.confirmDelete,
          onClear: batch.clear,
        }}
      />
      <WorkDetailDrawer
        work={detailWork}
        onClose={onCloseDetail}
        onPreview={onPreview}
        onFolder={onFolder}
        onJumpPlan={onJumpPlan}
        onOpenFull={onOpenFull}
      />
      <PreviewModal work={preview} onClose={onClosePreview} />
      <PublishReportDrawer
        open={reportOpen}
        onClose={onCloseReport}
        filledCount={filledCount}
        pendingCount={pendingCount}
      />
    </>
  );
}

/** 页头：标题计数随当前剧范围，副标题在单剧 Tab 下收敛到该剧。 */
function WorksHeader({
  count,
  dramaName,
  onReport,
  onSelfcheck,
}: {
  count: number;
  dramaName: string | null;
  onReport: () => void;
  onSelfcheck: () => void;
}): React.ReactElement {
  return (
    <PageHeader
      title="成片库"
      chip={`共 ${String(count)} 个`}
      desc={
        dramaName
          ? `${dramaName} 的成片：异常挑片、批量整理、追溯回方案；正常质检收敛为一个状态，异常才占视觉。`
          : '按剧分组的全部成片：异常挑片、批量整理、追溯回方案；正常质检收敛为一个状态，异常才占视觉。'
      }
      actions={
        <span style={{ display: 'flex', gap: tokens.spaceSm }}>
          <Button icon={<BarChartOutlined />} onClick={onReport}>
            数据报告
          </Button>
          <Button icon={<SafetyCertificateOutlined />} onClick={onSelfcheck}>
            补测自检
          </Button>
        </span>
      }
    />
  );
}

/** 加载失败横幅：错误原文不截断；手里还有旧数据时如实标注「可能已过期」。 */
function FailureBanner({
  error,
  stale,
  onRetry,
}: {
  error: string;
  stale: boolean;
  onRetry: () => Promise<void>;
}): React.ReactElement | null {
  if (error === '') return null;
  return (
    <Alert
      type="error"
      showIcon
      title={
        stale
          ? `成品列表刷新失败（下列内容可能已过期）：${error}`
          : `成品列表加载失败：${error}`
      }
      action={
        <Button size="small" onClick={() => { void onRetry(); }}>
          重试
        </Button>
      }
    />
  );
}

/** 回填引导横幅（数据回流 W8 的运营半边）：出片超 72h 未录入才出现——直达最旧一条详情页。 */
function BackfillBanner({
  count,
  oldestId,
  onGo,
}: {
  count: number;
  oldestId?: string;
  onGo: () => void;
}): React.ReactElement | null {
  if (count <= 0 || oldestId === undefined) return null;
  return (
    <Alert
      type="info"
      showIcon
      title={`${String(count)} 条成片已出片超 72 小时，还没回填发布数据——发布后在详情页花十秒填播放/完播率，对账与 A/B 都吃这份数据。`}
      action={
        <Button size="small" type="primary" onClick={onGo}>
          去回填最早一条
        </Button>
      }
    />
  );
}

interface WorksBodyProps {
  loading: boolean;
  error: string;
  hasAnyWork: boolean;
  visibleCount: number;
  filter: WorksFilterKey;
  query: string;
  view: WorksViewMode;
  groups: ReturnType<typeof groupWorks>;
  showGroupHead: boolean;
  covers: Map<string, string>;
  selectedIds: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onOpenDetail: (work: WorkItem) => void;
  onOpenFull: (work: WorkItem) => void;
  onPreview: (work: WorkItem) => void;
  onJumpPlan: (work: WorkItem) => void;
  onFolder: (work: WorkItem) => void;
}

function WorksBody(props: WorksBodyProps): React.ReactElement {
  const { loading, error, hasAnyWork, visibleCount, filter, query, view } = props;
  if (loading) {
    return error === '' ? <Card loading /> : <Empty description="什么都没取到——先修复上面的错误" />;
  }
  if (!hasAnyWork) {
    return (
      <Card>
        <Empty description="还没有完成的成片——去项目里生成并导出第一个作品吧" />
      </Card>
    );
  }
  if (visibleCount === 0) {
    const filterLabel = WORKS_FILTERS.find((item) => item.key === filter)?.label ?? '';
    const description = query.trim() !== ''
      ? `没有匹配「${query.trim()}」的成片，换个关键词或清空搜索试试。`
      : `「${filterLabel}」筛选下没有成片${filter === 'unchecked' ? '（全部都已自检）' : ''}`;
    return (
      <Card>
        <Empty description={description} />
      </Card>
    );
  }
  if (view === 'grid') return <PosterGroups {...props} />;
  return <ListGroups {...props} />;
}

/** 列表视图：全部剧时保留轻量分组头（剧名/条数/体积），单剧 Tab 下不重复显示。 */
function ListGroups(props: WorksBodyProps): React.ReactElement {
  const { groups, showGroupHead } = props;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      {groups.map((group) => {
        const bytes = group.works.reduce((sum, w) => sum + (w.size_bytes ?? 0), 0);
        const groupIds = group.works.map((w) => w.id);
        const allChecked = groupIds.length > 0 && groupIds.every((id) => props.selectedIds.has(id));
        const someChecked = groupIds.some((id) => props.selectedIds.has(id));
        const toggleGroupAll = (): void => {
          if (allChecked) {
            groupIds.forEach((id) => { if (props.selectedIds.has(id)) props.onToggle(id); });
          } else {
            groupIds.forEach((id) => { if (!props.selectedIds.has(id)) props.onToggle(id); });
          }
        };
        return (
          <section key={group.projectId}>
            {showGroupHead && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: tokens.spaceSm,
                  margin: `0 2px ${tokens.spaceSm}`,
                }}
              >
                <span
                  style={{
                    width: 3,
                    height: 14,
                    borderRadius: tokens.radiusDot,
                    background: tokens.colorPrimary,
                    alignSelf: 'center',
                  }}
                />
                <h3 style={{ margin: 0, fontSize: tokens.text.meta.size, fontWeight: tokens.text.cardTitle.weight, color: tokens.textPrimary }}>
                  {group.name}
                </h3>
                <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
                  {`${String(group.works.length)} 条`}
                </span>
                <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary, fontFamily: tokens.fontFamilyMono }}>
                  {groupSizeLabel(bytes)}
                </span>
              </div>
            )}
            <WorksListView
              works={group.works}
              covers={props.covers}
              selectedIds={props.selectedIds}
              allChecked={allChecked}
              someChecked={someChecked}
              onToggle={props.onToggle}
              onToggleAll={toggleGroupAll}
              onOpenDetail={props.onOpenDetail}
              onPreview={props.onPreview}
              onJumpPlan={props.onJumpPlan}
              onFolder={props.onFolder}
            />
          </section>
        );
      })}
    </div>
  );
}

/** 海报视图：保留既有竖卡网格（信息较全），作为列表之外的降噪浏览切换。 */
function PosterGroups(props: WorksBodyProps): React.ReactElement {
  const { groups, covers, selectedIds } = props;
  return (
    <>
      {groups.map((group) => (
        <PageSection
          key={group.projectId}
          title={group.name}
          extra={
            <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
              {`${String(group.works.length)} 条`}
            </span>
          }
          dense
        >
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))',
              gap: tokens.spaceLg,
              padding: tokens.spaceLg,
            }}
          >
            {group.works.map((work) => (
              <WorkCard
                key={work.id}
                work={work}
                projectCover={covers.get(work.project_id)}
                selected={selectedIds.has(work.id)}
                actions={{
                  onOpen: () => { props.onOpenFull(work); },
                  onPreview: () => { props.onPreview(work); },
                  onJumpPlan: () => { props.onJumpPlan(work); },
                  onFolder: () => { props.onFolder(work); },
                  onToggleSelect: () => { props.onToggle(work.id); },
                }}
              />
            ))}
          </div>
        </PageSection>
      ))}
    </>
  );
}

function groupSizeLabel(bytes: number): string {
  if (bytes >= 1073741824) return formatTotalGb(bytes);
  return formatSize(bytes);
}
