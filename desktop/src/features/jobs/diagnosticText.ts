/**
 * 失败作业诊断文本：一键复制给支持人员的结构化摘要。
 *
 * 只聚合 JobInfo 已有的字段与错误原文里可稳定提取的信息，不臆造错误码、尝试次数
 * 或组件版本——jobs 表当前没有这些列，编一个看似精确的数字比留空更糟。
 * 日志路径优先取后端运行时错误末尾的「完整日志：…」（见 audiocpp_runtime
 * format_server_exit），取不到时由调用方回退到全局 logs 目录。
 */
import type { JobInfo } from '@dramaclip/protocol';
import { computeSummary } from '../engines/assetState';
import { failureHeadline } from './jobFailure';
import { jobSubject, jobTypeLabel, type JobSubjectNames } from './jobMeta';

/** 后端把具体组件日志路径附在错误里的稳定前缀；路径以 .log 结尾，避免吞掉后续中文说明。 */
const EMBEDDED_LOG_RE = /完整日志[：:]\s*(.+?\.log)/i;

/** 从错误原文提取内嵌日志文件路径；没有则空串（调用方再决定是否回退日志目录）。 */
export function extractLogPath(error: string | null | undefined): string {
  if (typeof error !== 'string' || error === '') return '';
  const match = EMBEDDED_LOG_RE.exec(error);
  return match?.[1]?.trim() ?? '';
}

export interface JobDiagnosticContext {
  /** 应用版本（app:version）；取不到留空，不阻塞复制。 */
  readonly version?: string;
  /** 全局日志目录（appPaths().logs）；错误未带具体文件时作为日志位置。 */
  readonly logsDir?: string;
  /** 项目/模型名册，用于把 ref_id 翻译成人读主体；缺省退回 ref_id。 */
  readonly names?: JobSubjectNames;
}

function isoTime(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '未知';
  try {
    return new Date(ms).toISOString();
  } catch {
    return '未知';
  }
}

/** 生成单条失败作业的诊断文本；字段缺失统一落「—」，错误原文缺失也明确说明。 */
export function buildJobDiagnostic(job: JobInfo, ctx: JobDiagnosticContext = {}): string {
  const rawError = typeof job.error === 'string' ? job.error.trim() : '';
  const errorBlock = rawError !== '' ? rawError : '（服务端未给出错误原文）';
  const headline = failureHeadline(job.error ?? '');
  const embeddedLog = extractLogPath(job.error);
  const logLocation = embeddedLog !== '' ? embeddedLog : (ctx.logsDir ?? '');
  const subject = ctx.names !== undefined
    ? jobSubject(job, ctx.names)
    : (job.ref_id !== null && job.ref_id !== '' ? job.ref_id : '—');
  const runtime = job.compute && job.compute.length > 0 ? computeSummary(job.compute) : '';

  const lines: (string | null)[] = [
    'DramaClip 故障诊断信息',
    `任务类型：${jobTypeLabel(job.type)}（${job.type}）`,
    `任务主体：${subject}`,
    `任务状态：${job.status}`,
    `创建时间：${isoTime(job.created_at)}`,
    `最近更新：${isoTime(job.updated_at)}`,
    `任务 ID：${job.id}`,
    `关联 ID：${job.ref_id !== null && job.ref_id !== '' ? job.ref_id : '—'}`,
    `根因摘要：${headline !== '' ? headline : '—'}`,
    runtime !== '' ? `运行回执：${runtime}` : null,
    `日志位置：${logLocation !== '' ? logLocation : '—'}`,
    ctx.version !== undefined && ctx.version !== '' ? `应用版本：${ctx.version}` : null,
    '',
    '错误原文：',
    errorBlock,
  ];
  return lines.filter((line): line is string => line !== null).join('\n');
}
