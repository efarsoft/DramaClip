/** 阶段·挑方案（规格 §6 的 ④）：只读方案卡 → 勾选 → 开始出片；卡头覆盖度行常驻（静默清单第 2 条），
 * 底栏成本预估一期口径（意见08）：条数 + 磁盘（估），耗时/LLM 没有实测口径就是「—」。 */
import { Alert, Button, Empty, Tooltip } from 'antd';
import { useEffect, useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import type { NarrationPlan } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { recommendedIds, copyVerdict } from './planCards';
import { PlanCard } from './PlanCard';
import { coverageOf, estimateDisk, type Coverage } from './produceView';
import type { ExportQueue } from './useExportQueue';
import type { PlanBatch } from './usePlanBatch';

const NO_METRIC_TIP = '暂无渲染侧实测口径——预估错了是噪音，不预估是诚实（意见08）';
const monoSpan: React.CSSProperties = { fontFamily: tokens.fontFamilyMono };

/** 勾选集合的纯翻转（选中→剔除，未选→追加）。 */
const toggleId = (ids: string[], id: string): string[] =>
  ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];

export function PlanPickList({
  batch,
  queue,
  episodeCount,
  avgBytes,
  episodeCovers = {},
}: {
  batch: PlanBatch;
  queue: ExportQueue;
  /** 全剧集数（覆盖度行的分母）；拿不到传 0，覆盖度行缺席而不是显示 0/0。 */
  episodeCount: number;
  /** 本剧已完成成片的实测均值字节（磁盘预估系数）；null = 无实测口径。 */
  avgBytes: number | null;
  /** 源集封面（音画同步·降级态）：方案卡显示「取材第几集」的画面参考。 */
  episodeCovers?: Record<string, { cover: string | null; number: number }>;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  const [recommended, setRecommended] = useState<string[]>([]);
  const plans = batch.plans;

  // 默认推荐：每模式勾 2 条（有评分取前两名，无分取批次前两个可出片）——不用盲选
  useEffect(() => {
    const ids = recommendedIds(plans);
    setRecommended(ids);
    setPicked(ids);
  }, [plans]);

  if (plans.length === 0) {
    return <NoPlansSection planning={batch.planning} />;
  }

  const coverage = coverageOf(plans, episodeCount);
  const disk = estimateDisk(picked.length, avgBytes);
  // 选中的这几条里有几条念不通：卡面各写一行太散，出片前要一个合计（U4）
  const pickedPlans = plans.filter((plan) => picked.includes(plan.id));
  const dirtyPlans = pickedPlans.filter((plan) => copyVerdict(plan) === 'issue');
  return (
    <PageSection
      title="挑方案，去出片"
      dense
      extra={coverage === null ? undefined : <CoverageChip coverage={coverage} />}
    >
      {/* minmax(min(280px, 100%), 1fr)：窗口窄于 280 时列宽跟容器走，而不是顶出横向滚动 */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(min(280px, 100%), 1fr))', gap: tokens.spaceMd }}>
        {plans.map((plan) => (
          <PlanCard
            key={plan.id}
            plan={plan}
            episodeCovers={episodeCovers}
            recommended={recommended.includes(plan.id)}
            checked={picked.includes(plan.id)}
            onToggle={() => { setPicked((prev) => toggleId(prev, plan.id)); }}
            onReroll={() => { void batch.rerollOne(plan); }}
            rerolling={batch.planning}
          />
        ))}
      </div>
      <ProduceBar
        count={picked.length}
        total={plans.length}
        dirtyCount={dirtyPlans.length}
        planning={batch.planning}
        onRerollDirty={() => {
          void batch.rerollMany(dirtyPlans);
        }}
        submitting={queue.submitting}
        diskGb={disk.diskGb}
        diskSource={disk.source}
        rejected={queue.rejected.map((item) => `${modeLabel(planMode(plans, item.plan_id))}—${item.reason}`)}
        error={queue.error}
        onProduce={() => {
          void queue.run(picked);
        }}
      />
    </PageSection>
  );
}

/** 还没有方案：区分「正在产出」与「还没点生成」两种空，不混成一句话。 */
function NoPlansSection({ planning }: { planning: boolean }): React.ReactElement {
  return (
    <PageSection title="挑方案，去出片" dense>
      <Empty
        description={planning ? '方案正在一条条产出' : '选好模式、定每个模式几条，点「生成方案」'}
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
  rejected,
  error,
  onProduce,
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
  rejected: string[];
  error: string;
  onProduce: () => void;
}) {
  const clean = count - dirtyCount;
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
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          成本预估
        </span>
        <CostChip label="成片" value={`${String(count)} 条`} dim={false} tooltip="" />
        <CostChip label="磁盘" value={diskGb ?? '—'} dim={diskGb === null} tooltip={diskSource} />
        <CostChip label="耗时" value="—" dim tooltip={NO_METRIC_TIP} />
        <CostChip label="LLM 成稿" value="—" dim tooltip={NO_METRIC_TIP} />
        <Button type="primary" style={{ marginLeft: 'auto' }} disabled={count === 0} loading={submitting} onClick={onProduce}>
          开始出片
        </Button>
      </div>
      {rejected.length > 0 && (
        <Alert style={{ marginTop: tokens.spaceMd }} type="warning" showIcon title={`未进入出片队列 ${String(rejected.length)} 条：${rejected.join('；')}`} />
      )}
      {error !== '' && <Alert style={{ marginTop: tokens.spaceMd }} type="error" showIcon title={error} />}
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
