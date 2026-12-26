import { describe, expect, it } from 'vitest';
import type { JobInfo } from '@dramaclip/protocol';
import { buildJobDiagnostic, extractLogPath } from '../diagnosticText';
import { jobTypeLabel } from '../jobMeta';

function failedJob(overrides: Partial<JobInfo> = {}): JobInfo {
  return {
    id: 'job-1234567890',
    type: 'export',
    ref_id: 'export-ref-abcdef',
    status: 'failed',
    progress: 0.4,
    error: '渲染失败：编码器退出\n完整日志：D:/data/logs/ffmpeg-1.log',
    created_at: 1700000000000,
    updated_at: 1700000060000,
    ...overrides,
  };
}

describe('extractLogPath', () => {
  it('从后端「完整日志：」后缀提取 .log 路径', () => {
    expect(extractLogPath('进程退出\n完整日志：D:/data/logs/audiocpp-server-8080.log')).toBe(
      'D:/data/logs/audiocpp-server-8080.log',
    );
  });

  it('兼容中文冒号与路径尾部空白', () => {
    expect(extractLogPath('完整日志： E:\\logs\\backend.log  ')).toBe('E:\\logs\\backend.log');
  });

  it('没有日志路径时返回空串，不吞普通错误文本', () => {
    expect(extractLogPath('渲染失败：磁盘空间不足')).toBe('');
    expect(extractLogPath(null)).toBe('');
    expect(extractLogPath(undefined)).toBe('');
  });
});

describe('buildJobDiagnostic', () => {
  it('聚合类型、主体、时间、ID、根因、日志、版本与错误原文', () => {
    const text = buildJobDiagnostic(failedJob(), {
      version: '2.3.1',
      logsDir: 'D:/data/logs',
    });

    expect(text).toContain(`任务类型：${jobTypeLabel('export')}（export）`);
    expect(text).toContain('export-ref-abcdef');
    expect(text).toContain('job-1234567890');
    expect(text).toContain(new Date(1700000060000).toISOString());
    expect(text).toContain('日志位置：D:/data/logs/ffmpeg-1.log');
    expect(text).toContain('应用版本：2.3.1');
    expect(text).toContain('渲染失败：编码器退出');
  });

  it('错误未内嵌日志时回退到全局日志目录', () => {
    const job = failedJob({ error: '磁盘空间不足' });
    const text = buildJobDiagnostic(job, { logsDir: 'D:/data/logs' });
    expect(text).toContain('日志位置：D:/data/logs');
  });

  it('用名册把 ref 翻译成人读项目名', () => {
    const job = failedJob({ type: 'analysis', ref_id: 'proj-1' });
    const text = buildJobDiagnostic(job, {
      names: { projects: new Map([['proj-1', '工地回旋镖']]), models: new Map() },
    });
    expect(text).toContain('任务主体：工地回旋镖');
  });

  it('错误、关联、版本、时间缺失时落占位而不是抛错或出现 undefined', () => {
    const job = failedJob({
      error: null,
      ref_id: null,
      created_at: 0,
      updated_at: 0,
    });
    const text = buildJobDiagnostic(job);

    expect(text).toContain('错误原文：\n（服务端未给出错误原文）');
    expect(text).toContain('关联 ID：—');
    expect(text).toContain('创建时间：未知');
    expect(text).toContain('日志位置：—');
    expect(text).not.toContain('undefined');
    expect(text).not.toContain('应用版本');
  });
});
