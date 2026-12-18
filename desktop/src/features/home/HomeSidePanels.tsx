/** 首页右栏：渲染队列与最近完成成片；只展示已有 RPC/Store 数据。 */
import { ArrowRightOutlined, PlayCircleFilled } from '@ant-design/icons';
import { App as AntdApp } from 'antd';
import { useState, type ReactElement } from 'react';
import type { JobInfo, WorkItem } from '@dramaclip/protocol';
import { exportApi } from '../../services/client';
import { isActiveJob, useJobsStore } from '../../stores/jobs';
import { HomePanel } from './HomePanel';
import { whenLabel } from './relativeTime';

function formatDuration(seconds: number | undefined): string {
  if (seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) return '';
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return `${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`;
}

/** 已耗时 mm:ss（服务端时钟量 elapsed，不掺本机时钟）。 */
function elapsedLabel(fromMs: number, nowMs: number | null): string {
  if (nowMs === null || !Number.isFinite(fromMs) || fromMs <= 0) return '';
  const elapsed = Math.max(nowMs - fromMs, 0);
  const minutes = Math.floor(elapsed / 60_000);
  const rest = Math.floor((elapsed % 60_000) / 1000);
  return `${String(minutes)}:${String(rest).padStart(2, '0')}`;
}

export function HomeQueuePanel(): ReactElement {
  const jobs = useJobsStore((state) => state.jobs);
  const available = useJobsStore((state) => state.available);
  const serverTimeMs = useJobsStore((state) => state.serverTimeMs);
  const setDrawerOpen = useJobsStore((state) => state.setDrawerOpen);
  // 渲染队列只认 export 类任务（KPI 同口径）：分析/规划走「我的剧」行与待办。
  const exports = jobs.filter((job) => job.type === 'export');
  const active = exports.filter(isActiveJob).slice(0, 3);
  // 失败行排除已被新一轮 retry 顶替的：retry 建新 job，旧失败行是历史不是现状。
  const activeRefs = new Set(exports.filter(isActiveJob).map((job) => job.ref_id ?? ''));
  const failed = exports.filter((job) => job.status === 'failed' && !activeRefs.has(job.ref_id ?? '')).slice(0, 2);

  return (
    <HomePanel
      title="渲染队列"
      subtitle="成片导出任务的实时进度"
      extra={
        <button
          type="button"
          className="dc-home-side-link"
          onClick={() => {
            setDrawerOpen(true);
          }}
        >
          全部 <ArrowRightOutlined />
        </button>
      }
    >
      {active.length === 0 && failed.length === 0 ? (
        <div className="dc-home-empty-note">
          {available ? '没有正在渲染的任务，提交方案后会在这里排队。' : '任务状态暂时取不到，可在任务中心重试。'}
        </div>
      ) : (
        [...active, ...failed].map((job) => (
          <QueueItem
            key={job.id}
            job={job}
            serverTimeMs={serverTimeMs}
            onOpen={() => {
              setDrawerOpen(true);
            }}
          />
        ))
      )}
    </HomePanel>
  );
}

function QueueItem({
  job,
  serverTimeMs,
  onOpen,
}: {
  job: JobInfo;
  serverTimeMs: number | null;
  onOpen: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const requestRefresh = useJobsStore((state) => state.requestRefresh);
  const [retrying, setRetrying] = useState(false);
  const active = isActiveJob(job);
  const failed = job.status === 'failed';
  const progress = Math.max(0, Math.min(100, Math.round(job.progress)));
  const title = job.label?.trim() ? job.label : job.type;
  const elapsed = active ? elapsedLabel(job.created_at, serverTimeMs) : '';

  const retry = (): void => {
    // export 类 job 的 ref_id 就是 export_id：重试走真实 export.retry，不造假开关。
    if (!job.ref_id) return;
    setRetrying(true);
    exportApi
      .retry(job.ref_id)
      .then(() => {
        message.success('已重新提交渲染');
        requestRefresh();
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        setRetrying(false);
      });
  };

  if (failed) {
    return (
      <div className="dc-queue-item">
        <div className="dc-queue-top">
          <span className="dc-home-pill is-bad">失败</span>
          <span className="dc-queue-name" title={title}>{title}</span>
        </div>
        <div className="dc-queue-sub">
          <span className="is-bad" title={job.error ?? undefined}>
            {job.error?.trim() ? job.error : '渲染失败，可重试'}
          </span>
          {job.ref_id && (
            <button
              type="button"
              className="dc-queue-retry"
              disabled={retrying}
              onClick={retry}
            >
              {retrying ? '提交中' : '重试'}
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <button type="button" className="dc-queue-item is-clickable" onClick={onOpen}>
      <div className="dc-queue-top">
        <span className="dc-home-pill is-run">{`${String(progress)}%`}</span>
        <span className="dc-queue-name" title={title}>{title}</span>
        {elapsed !== '' && <span className="dc-queue-elapsed">{elapsed}</span>}
      </div>
      <div className="dc-home-queue-track"><i style={{ width: `${String(progress)}%` }} /></div>
      <div className="dc-queue-sub">
        <span>{job.label?.trim() ? job.label : '渲染中'}</span>
        <span>{job.status === 'pending' ? '排队中' : '处理中'}</span>
      </div>
    </button>
  );
}

export function RecentWorksPanel({
  works,
  serverTimeMs,
  onNavigate,
}: {
  works: readonly WorkItem[];
  serverTimeMs: number;
  onNavigate: (path: string) => void;
}): ReactElement {
  const recent = [...works]
    .sort((a, b) => (b.completed_at ?? 0) - (a.completed_at ?? 0))
    .slice(0, 5);

  return (
    <HomePanel
      title="最近成片"
      subtitle="跨项目成片库的最新结果"
      extra={
        <button
          type="button"
          className="dc-home-side-link"
          onClick={() => {
            onNavigate('/works');
          }}
        >
          成片库 <ArrowRightOutlined />
        </button>
      }
    >
      {recent.length === 0 ? (
        <div className="dc-home-empty-note">完成渲染的成片会出现在这里，可直接播放、打开目录或发布。</div>
      ) : (
        recent.map((work) => {
          const duration = formatDuration(work.duration_s);
          const time =
            work.completed_at !== undefined
              ? whenLabel(work.completed_at, serverTimeMs, { yesterdayClock: true })
              : '';
          const meta = [duration, time].filter((part) => part !== '').join(' · ');
          const title = work.angle?.trim() ? `${work.project_name} · ${work.angle}` : work.project_name;
          return (
            <button
              key={work.id}
              type="button"
              className="dc-home-recent-item"
              onClick={() => {
                onNavigate(`/works/${work.id}`);
              }}
            >
              <span className="dc-home-recent-thumb"><PlayCircleFilled /></span>
              <span className="dc-home-item-main">
                <span className="dc-home-item-title" title={title}>{title}</span>
                <span className="dc-home-item-meta">{meta || '已完成'}</span>
              </span>
              <span className="dc-home-pill is-ok">完成</span>
            </button>
          );
        })
      )}
    </HomePanel>
  );
}
