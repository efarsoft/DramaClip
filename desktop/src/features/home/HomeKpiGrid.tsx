/** 首页顶部四项真实聚合指标（2026-12 设计稿）：我的剧/素材分析/待审查方案/渲染队列；
 * 无法统计时显示“—”，不伪造进度或增量。 */
import {
  BarChartOutlined,
  FileSearchOutlined,
  FolderOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import type { ReactElement, ReactNode } from 'react';
import type { ExportQueueStats, WorkbenchStats } from './stats';

export function HomeKpiGrid({
  stats,
  recentDramaCount,
  analysisPercent,
  analyzedTotal,
  episodeTotal,
  pendingReview,
  exportQueue,
}: {
  stats: WorkbenchStats;
  recentDramaCount: number;
  analysisPercent: number | null;
  analyzedTotal: number;
  episodeTotal: number;
  /** null = 取失败，显示「—」不显示 0。 */
  pendingReview: number | null;
  exportQueue: ExportQueueStats;
}): ReactElement {
  const reviewDesc = pendingReview === null
    ? '方案状态待服务端汇总'
    : pendingReview > 0
      ? '需要确认取材与旁白'
      : '没有待确认的方案';
  const queueDescription = !stats.jobsAvailable
    ? '任务状态未知'
    : exportQueue.runningCount > 0
      ? (exportQueue.etaLabel || '渲染处理中')
      : exportQueue.failedCount > 0
        ? `${String(exportQueue.failedCount)} 个失败任务待重试`
        : '当前没有渲染任务';
  const queueTone = exportQueue.failedCount > 0 && exportQueue.runningCount === 0
    ? 'warn'
    : exportQueue.runningCount > 0
      ? 'info'
      : undefined;

  return (
    <section className="dc-home-kpis" aria-label="工作台概览">
      <Kpi
        label="我的剧"
        icon={<FolderOutlined />}
        value={String(stats.dramaCount)}
        unit="部"
        desc={recentDramaCount > 0 ? `${String(recentDramaCount)} 部近 7 天有更新` : '还没有近期更新'}
      />
      <Kpi
        label="素材分析"
        icon={<BarChartOutlined />}
        value={analysisPercent === null ? '—' : `${String(analyzedTotal)}/${String(episodeTotal)}`}
        unit={analysisPercent === null ? undefined : '集'}
        desc={analysisPercent === null ? '分析进度待服务端汇总' : `已完成 ${String(analysisPercent)}%`}
        progress={analysisPercent}
      />
      <Kpi
        label="待审查方案"
        icon={<FileSearchOutlined />}
        value={pendingReview === null ? '—' : String(pendingReview)}
        desc={reviewDesc}
        tone={pendingReview !== null && pendingReview > 0 ? 'warn' : undefined}
      />
      <Kpi
        label="渲染队列"
        icon={<ThunderboltOutlined />}
        value={exportQueue.runningValue}
        unit={stats.jobsAvailable && exportQueue.runningCount > 0 ? '项' : undefined}
        desc={queueDescription}
        tone={queueTone}
      />
    </section>
  );
}

function Kpi({
  label,
  icon,
  value,
  unit,
  desc,
  progress,
  tone,
}: {
  label: string;
  icon: ReactNode;
  value: string;
  unit?: string;
  desc: string;
  progress?: number | null;
  tone?: 'warn' | 'info';
}): ReactElement {
  const normalizedProgress = progress === null || progress === undefined
    ? null
    : Math.max(0, Math.min(100, progress));

  return (
    <article className="dc-home-kpi">
      <div className="dc-home-kpi-top">
        <span>{label}</span>
        <span className="dc-home-kpi-icon">{icon}</span>
      </div>
      <div className="dc-home-kpi-value">
        {value}
        {unit && <small>{unit}</small>}
      </div>
      {normalizedProgress === null ? (
        <div className={`dc-home-kpi-desc${tone ? ` is-${tone}` : ''}`}>{desc}</div>
      ) : (
        <>
          <div className="dc-home-track">
            <i style={{ width: `${String(normalizedProgress)}%` }} />
          </div>
          <div className="dc-home-kpi-desc">{desc}</div>
        </>
      )}
    </article>
  );
}
