/** 工作台：回答“今天该干什么”。无论有没有剧都直接渲染仪表盘，
 * 无剧时由 KPI 归零、待办引导与「导入新剧」承接，不再使用整屏欢迎空态。 */
import { App as AntdApp } from 'antd';
import { useCallback, type ReactElement } from 'react';
import type { JobInfo } from '@dramaclip/protocol';
import { restartService } from '../../services/client';
import { useCreateDrama } from './useCreateDrama';
import { HomeDashboard } from './HomeDashboard';
import { buildStats, exportQueueStats } from './stats';
import { buildDramas, buildTodos, type FailedJob } from './todos';
import { useWorkbench } from './useWorkbench';
import './homeWorkspace.css';

const PROJECT_JOB_TYPES = new Set(['prescreen', 'analysis', 'narration']);

export function HomePage(): ReactElement {
  const { data, ready } = useWorkbench();
  const { creating, onCreate } = useCreateDrama();
  const { message } = AntdApp.useApp();

  const onRestart = useCallback(() => {
    restartService().catch((error: unknown) => {
      message.error(error instanceof Error ? error.message : String(error));
    });
  }, [message]);

  const dramas = buildDramas(data.projects, data.works);
  const todos = buildTodos({
    serviceDown: !ready,
    models: data.models,
    llmConfigured: data.llmBaseUrl !== '',
    dramas,
    failedJobs: failedJobs(data.jobs),
    jobsAvailable: data.jobsAvailable,
    jobsError: data.jobsError,
    serverTimeMs: data.serverTimeMs,
  });
  const stats = buildStats({
    dramaCount: data.projects.length,
    running: data.jobs
      .filter((job) => job.status === 'running' || job.status === 'pending')
      .map((job) => ({ id: job.id, progress: job.progress, createdAtMs: job.created_at })),
    serverTimeMs: data.serverTimeMs,
    jobsAvailable: data.jobsAvailable,
    works: data.works,
  });
  const queue = exportQueueStats(data.jobs, data.jobsAvailable, data.serverTimeMs);
  const hasDramas = data.projects.length > 0;
  const headline = homeHeadline({
    hasDramas,
    ready,
    jobsAvailable: data.jobsAvailable,
    runningCount: stats.runningCount,
    failedCount: failedJobs(data.jobs).length,
    pendingReview: data.pendingReview,
    exportRunning: queue.runningCount,
    heroName: dramas.length > 0 ? dramas[0]?.name ?? '' : '',
  });

  return (
    <HomeDashboard
      eyebrow={headline.eyebrow}
      title={headline.title}
      subtitle={headline.subtitle}
      data={data}
      stats={stats}
      todos={todos}
      creating={creating}
      onCreate={onCreate}
      onRestartService={onRestart}
    />
  );
}

function failedJobs(jobs: readonly JobInfo[]): FailedJob[] {
  const superseded = new Set(
    jobs
      .filter((job) => (job.status === 'pending' || job.status === 'running') && PROJECT_JOB_TYPES.has(job.type))
      .map((job) => `${job.type}:${job.ref_id ?? ''}`),
  );
  return jobs
    .filter(
      (job) =>
        job.status === 'failed' &&
        PROJECT_JOB_TYPES.has(job.type) &&
        !superseded.has(`${job.type}:${job.ref_id ?? ''}`),
    )
    .map((job) => ({
      id: job.id,
      type: job.type,
      refId: job.ref_id ?? null,
      error: job.error ?? '',
    }));
}

function homeHeadline(input: {
  hasDramas: boolean;
  ready: boolean;
  jobsAvailable: boolean;
  runningCount: number;
  failedCount: number;
  pendingReview: number | null;
  exportRunning: number;
  heroName: string;
}): { eyebrow: string; title: string; subtitle: string } {
  const now = new Date();
  // 设计稿眉题是英文星期 + 中文日期：全大写星期排在前更醒目（示例见原型 page-head 的 eyebrow）。
  const weekEn = ['SUNDAY', 'MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY'][now.getDay()] ?? '';
  const hour = now.getHours();
  const greeting =
    hour < 6 ? '夜深了' : hour < 12 ? '上午好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好';
  const eyebrow = `${weekEn} · ${String(now.getMonth() + 1)}月${String(now.getDate())}日`;
  const title = input.hasDramas ? `${greeting}，继续把片子做完` : `${greeting}，从第一部剧开始`;

  // 设计稿副题：审查与渲染是“接下来要干的事”，优先级高于泛泛的在跑统计。
  const reviewPart = input.pendingReview !== null && input.pendingReview > 0
    ? `《${input.heroName}》有 ${String(input.pendingReview)} 个方案待审查`
    : '';
  const exportPart = input.exportRunning > 0
    ? `另有 ${String(input.exportRunning)} 个渲染任务正在进行`
    : '';
  const parts = [reviewPart, exportPart].filter((part) => part !== '');

  let subtitle = parts.length > 0 ? parts.join('，') + '。' : '从最近一部剧继续，或先处理今日待办。';
  if (!input.ready) subtitle = '本地服务正在启动，项目与任务数据会在就绪后自动加载。';
  else if (!input.jobsAvailable) subtitle = '任务状态暂时取不到，可先查看项目资料、模型配置与待办提示。';
  else if (parts.length === 0 && input.runningCount > 0) {
    subtitle = input.failedCount > 0
      ? `${String(input.runningCount)} 个任务进行中，另有 ${String(input.failedCount)} 个失败任务需要处理。`
      : `${String(input.runningCount)} 个任务正在进行，完成后会在这里更新结果。`;
  } else if (parts.length === 0 && input.failedCount > 0) {
    subtitle = `${String(input.failedCount)} 个失败任务需要处理，处理后即可继续生成与渲染。`;
  }

  return { eyebrow, title, subtitle };
}
