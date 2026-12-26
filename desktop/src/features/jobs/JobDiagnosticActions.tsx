/**
 * 失败作业的一键诊断动作：复制结构化诊断、打开日志位置。
 *
 * 复制时才异步取版本与日志目录，避免作业列表里每条失败行挂载都打一次 IPC；
 * 日志优先定位错误原文内嵌的具体组件日志，取不到再打开全局 logs 目录。
 */
import { App as AntdApp, Button } from 'antd';
import { useState } from 'react';
import type { JobInfo } from '@dramaclip/protocol';
import { appPaths, appVersion, revealInFolder } from '../../services/client';
import { buildJobDiagnostic, extractLogPath } from './diagnosticText';
import type { JobSubjectNames } from './jobMeta';

interface JobDiagnosticActionsProps {
  job: JobInfo;
  names: JobSubjectNames;
}

export function JobDiagnosticActions({ job, names }: JobDiagnosticActionsProps) {
  const { message } = AntdApp.useApp();
  const [copying, setCopying] = useState(false);
  const embeddedLog = extractLogPath(job.error);

  const openLogs = async (): Promise<void> => {
    try {
      let target = embeddedLog;
      if (target === '') {
        const paths = await appPaths();
        target = paths.logs;
      }
      if (target === '') {
        message.info('日志目录还没取到，请稍后再试');
        return;
      }
      const result = await revealInFolder(target);
      if (!result.ok) message.info(result.reason ?? '打不开日志位置');
    } catch {
      message.error('打不开日志位置，可稍后在设置页「常用目录」手动打开日志目录');
    }
  };

  const copyDiagnostic = async (): Promise<void> => {
    setCopying(true);
    try {
      // 版本/路径都是辅助信息：任一 IPC 失败都降级为空，不阻断错误原文复制。
      const [version, paths] = await Promise.all([
        appVersion().catch(() => ''),
        appPaths().catch(() => null),
      ]);
      const text = buildJobDiagnostic(job, {
        version,
        logsDir: paths?.logs ?? '',
        names,
      });
      await navigator.clipboard.writeText(text);
      message.success('诊断信息已复制，可直接粘贴给支持人员');
    } catch {
      message.error('复制失败：系统剪贴板不可用，可先打开日志目录获取现场');
    } finally {
      setCopying(false);
    }
  };

  return (
    <>
      <Button
        type="link"
        size="small"
        style={{ padding: 0 }}
        loading={copying}
        onClick={() => void copyDiagnostic()}
      >
        复制诊断
      </Button>
      <Button
        type="link"
        size="small"
        style={{ padding: 0 }}
        onClick={() => void openLogs()}
      >
        {embeddedLog !== '' ? '打开日志文件' : '打开日志目录'}
      </Button>
    </>
  );
}
