/**
 * 任务中心抽屉：全局唯一任务入口（队列页的前身，卷二 §4.3）。
 * 三条诚实纪律：不编速度/ETA（jobs 里没有，只有 % + 阶段词 + 服务端时钟差）；
 * 失败行 error 原文不截断且给「去处理」；取消被拒时把服务端 reason 原样说出来。
 * 行内三段与过滤工具条在 ./JobRow（300 行红线拆出）。
 */
import { Fragment, useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import { Alert, Button, Drawer, Empty } from 'antd';
import { useNavigate } from 'react-router-dom';
import type { JobInfo } from '@dramaclip/protocol';
import { analysisApi, exportApi, jobsApi, modelsApi, projectApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { useJobsStore } from '../../stores/jobs';
import { dominantFailure, type FailureGroup } from './jobFailure';
import {
  EMPTY_NAMES,
  isActiveJob,
  sortJobs,
  summarizeJobs,
  type JobSubjectNames,
} from './jobMeta';
import { JobRow, JobsToolbar, type CancelNote } from './JobRow';

type Filter = 'all' | 'failed' | 'active';

function matches(job: JobInfo, filter: Filter): boolean {
  if (filter === 'failed') return job.status === 'failed';
  if (filter === 'active') return isActiveJob(job);
  return true;
}

export function JobDrawer(): ReactElement {
  const open = useJobsStore((state) => state.drawerOpen);
  const setOpen = useJobsStore((state) => state.setDrawerOpen);
  return (
    <Drawer
      title="任务中心"
      placement="right"
      size={430}
      open={open}
      onClose={() => {
        setOpen(false);
      }}
    >
      {open && <JobsBody />}
    </Drawer>
  );
}

function JobsBody(): ReactElement {
  const jobs = useJobsStore((state) => state.jobs);
  const available = useJobsStore((state) => state.available);
  const error = useJobsStore((state) => state.error);
  const serverTimeMs = useJobsStore((state) => state.serverTimeMs);
  const open = useJobsStore((state) => state.drawerOpen);
  const names = useJobSubjects(open);
  const [filter, setFilter] = useState<Filter>('all');
  const [notes, cancel] = useCancelJob();
  const [retryNotes, setRetryNotes] = useState<Readonly<Record<string, string>>>({});
  const batchRetry = useBatchRetryExports();
  // 回调走派发（只吃 jobId，任务参数从 store 现查）：引用跨渲染稳定，JobRow 的 memo 才有意义。
  const retry = useCallback((jobId: string): void => {
    // 单条重试：模型下载/分析/导出三类有单条 API；narration 的重跑依赖页面上下文
    // （方案参数），保持「去处理」路由。
    const job = useJobsStore.getState().jobs.find((item) => item.id === jobId);
    if (job === undefined) return;
    setRetryNotes((prev) => ({ ...prev, [jobId]: '已重新提交' }));
    const finish = (reason: string): void => {
      setRetryNotes((prev) => ({ ...prev, [jobId]: reason }));
    };
    const call = (() => {
      if (job.type === 'model_download' && job.ref_id !== null && job.ref_id !== '') {
        return modelsApi.download(job.ref_id).then(() => '已重新提交下载');
      }
      if (job.type === 'analysis' && job.ref_id !== null && job.ref_id !== '') {
        return analysisApi.start(job.ref_id).then(() => '已重新提交分析');
      }
      if (job.type === 'export' && job.ref_id !== null && job.ref_id !== '') {
        // export 类任务的 ref_id 就是 export_id：重走真实 export.retry（2026-12-23
        // 统一失败动作），不再只把用户赶回页面。
        return exportApi.retry(job.ref_id).then(() => '已重新提交导出');
      }
      return Promise.reject(new Error('该任务类型请在对应页面重新发起'));
    })();
    call.catch((error: unknown) => {
      finish(error instanceof Error && error.message !== '' ? error.message : String(error));
    });
  }, []);

  // 批内所有失败的导出（去重 export_id）：给统一失败动作「只重跑失败条目」，
  // 不用逐条点或回导出页找。只在导出有失败时出现。
  const failedExportIds = batchRetry.ids;

  // 派生值挂 useMemo：轮询快照/切过滤才重算，别在每次渲染重复排序过滤 200 行。
  // hooks 纪律：必须挂在下方早退之前（取不到时的短路渲染不能跳 hook）。
  const summary = useMemo(() => summarizeJobs(jobs), [jobs]);
  const shown = useMemo(() => sortJobs(jobs).filter((job) => matches(job, filter)), [jobs, filter]);
  const failure = useMemo(() => dominantFailure(failedErrors(jobs)), [jobs]);

  if (!available) {
    return (
      <Alert
        type="error"
        showIcon
        title="任务状态取不到"
        description={`${error ?? '原因未知'}。恢复前这里无法列出任务；服务状态可在底部状态栏查看。`}
      />
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      {failure !== null && <FailureBanner group={failure} />}
      {failedExportIds.length > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
          <Button size="small" loading={batchRetry.busy} onClick={batchRetry.run}>
            重试全部失败导出（{String(failedExportIds.length)}）
          </Button>
          {batchRetry.note !== '' && (
            <span style={{ fontSize: tokens.text.badge.size, color: tokens.textSecondary }}>
              {batchRetry.note}
            </span>
          )}
        </div>
      )}
      <JobsToolbar
        total={jobs.length}
        failed={summary.failed}
        active={summary.active}
        filter={filter}
        onFilter={setFilter}
      />
      {shown.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有符合条件的任务" />}
      {shown.map((job) => {
        const retryNote = retryNotes[job.id];
        return (
          <Fragment key={job.id}>
            <JobRow
              job={job}
              names={names}
              serverTimeMs={serverTimeMs}
              note={notes[job.id]}
              onCancel={cancel}
              onRetry={job.type === 'model_download' || job.type === 'analysis' || job.type === 'export' ? retry : undefined}
            />
            {retryNote !== undefined && (
              <span style={{ fontSize: tokens.text.badge.size, color: tokens.textSecondary }}>
                {job.label ?? ''}：{retryNote}
              </span>
            )}
          </Fragment>
        );
      })}
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        仅显示最近变更的 200 条任务。
      </span>
      <SessionLogFeed />
    </div>
  );
}

/** 批量重试全部失败导出：去重 export_id → 逐条 export.retry；结果合并成一句注记。 */
function useBatchRetryExports(): {
  ids: string[];
  busy: boolean;
  note: string;
  run: () => void;
} {
  const jobs = useJobsStore((state) => state.jobs);
  const ids = useMemo(
    () => [
      ...new Set(
        jobs
          .filter((job) => job.status === 'failed' && job.type === 'export' && job.ref_id !== null && job.ref_id !== '')
          .map((job) => String(job.ref_id)),
      ),
    ],
    [jobs],
  );
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const run = useCallback((): void => {
    if (ids.length === 0) return;
    setBusy(true);
    setNote('');
    void Promise.allSettled(ids.map((id) => exportApi.retry(id))).then((results) => {
      const ok = results.filter((item) => item.status === 'fulfilled').length;
      const fail = results.length - ok;
      setNote(
        fail === 0
          ? `已重新提交 ${String(ok)} 条导出`
          : `已重新提交 ${String(ok)} 条，${String(fail)} 条提交失败`,
      );
      setBusy(false);
      useJobsStore.getState().requestRefresh();
    });
  }, [ids]);
  return { ids, busy, note, run };
}

/** 同一原因的失败归并成一条：一段「6 条全红」在用户眼里是全线崩溃，
 *  真相是「一个共用环节坏了，另外几条照常出片」——这句话必须由界面说出来。 */
function failedErrors(jobs: readonly JobInfo[]): string[] {
  return jobs
    .filter((job) => job.status === 'failed' && (job.error ?? '') !== '')
    .map((job) => job.error ?? '');
}

function FailureBanner({ group }: { group: FailureGroup }): ReactElement {
  const navigate = useNavigate();
  return (
    <Alert
      type="warning"
      showIcon
      title={`${String(group.count)} 条失败是同一个原因：${group.headline}`}
      description="其余任务不受影响。修好这一处再重跑这几条即可，不必从头开始。"
      action={
        group.route === null ? undefined : (
          <Button
            size="small"
            onClick={() => {
              void navigate(`/engines/${group.route?.tab ?? 'tts'}`);
            }}
          >
            {group.route.label}
          </Button>
        )
      }
    />
  );
}

/** 主体名册：抽屉打开时低频拉一次；拉不到就用空名册（退化成短 id，不阻塞任务行）。 */
export function useJobSubjects(open: boolean): JobSubjectNames {
  const [names, setNames] = useState<JobSubjectNames>(EMPTY_NAMES);
  useEffect(() => {
    if (!open) return;
    let stopped = false;
    void Promise.all([projectApi.list().catch(() => []), modelsApi.list().catch(() => [])]).then(
      ([projects, models]) => {
        if (stopped) return;
        setNames({
          projects: new Map(projects.map((item) => [item.id, item.name])),
          models: new Map(models.map((item) => [item.model_id, item.name])),
        });
      },
    );
    return () => {
      stopped = true;
    };
  }, [open]);
  return names;
}

function useCancelJob(): [Readonly<Record<string, CancelNote>>, (jobId: string) => void] {
  const [notes, setNotes] = useState<Readonly<Record<string, CancelNote>>>({});
  const cancel = useCallback((jobId: string): void => {
    setNotes((prev) => ({ ...prev, [jobId]: { kind: 'sending' } }));
    jobsApi
      .cancel(jobId)
      .then((result) => {
        setNotes((prev) => ({
          ...prev,
          [jobId]: result.cancelling
            ? { kind: 'cancelling' }
            : { kind: 'rejected', reason: result.reason ?? '不可取消' },
        }));
      })
      .catch((error: unknown) => {
        const reason = error instanceof Error && error.message !== '' ? error.message : String(error);
        setNotes((prev) => ({ ...prev, [jobId]: { kind: 'rejected', reason } }));
      });
  }, []);
  return [notes, cancel];
}


/** 本会话留痕（规格 §1.2 实时流）：log.append 按作业归档的滚动视图，只增不清——
 * 事后可查的账在 export_jobs.degraded_notes，这里只服务「作业进行中」的即时观察。 */
export function SessionLogFeed(): React.ReactElement {
  const notifyLog = useJobsStore((state) => state.notifyLog);
  if (notifyLog.length === 0) {
    return (
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        本会话暂无业务日志。
      </span>
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        本会话留痕（实时流，重启即失；事后账在任务与成片记录里）
      </span>
      <div style={{ maxHeight: 160, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {notifyLog.map((entry) => (
          <span
            key={entry.id}
            style={{
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              fontFamily: 'monospace',
              color: entry.level === 'warn' ? tokens.colorWarning : tokens.textTertiary,
              wordBreak: 'break-all',
            }}
          >
            {entry.jobId !== null ? `[${entry.jobId.slice(0, 6)}] ` : ''}
            {entry.message}
          </span>
        ))}
      </div>
    </div>
  );
}
