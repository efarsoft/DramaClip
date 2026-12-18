/** 工具箱来源选择行与作业状态：视频提取 / 语音转文字共用。 */
import { Button, Input, Spin } from 'antd';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';

export function SourcePicker({
  path,
  placeholder,
  buttonLabel,
  onPick,
}: {
  readonly path: string;
  readonly placeholder: string;
  readonly buttonLabel: string;
  readonly onPick: () => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
      <Input style={{ flex: 1 }} value={path} placeholder={placeholder} readOnly />
      <Button onClick={onPick}>{buttonLabel}</Button>
    </div>
  );
}

/** 运行中的进度提示与失败常驻原因（互斥；闲时不渲染，失败原因保留可读）。 */
export function JobStatus({
  busy,
  failReason,
  runningHint,
}: {
  readonly busy: boolean;
  readonly failReason: string;
  readonly runningHint: string;
}): ReactElement | null {
  if (busy) {
    return (
      <div
        style={{
          marginTop: tokens.spaceMd,
          display: 'flex',
          gap: tokens.spaceSm,
          alignItems: 'center',
        }}
      >
        <Spin size="small" />
        <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>{runningHint}</span>
      </div>
    );
  }
  if (failReason !== '') {
    return (
      <div style={{ marginTop: tokens.spaceMd, color: tokens.errorText, fontSize: tokens.text.meta.size }}>
        {`失败：${failReason}（请重试或更换文件）`}
      </div>
    );
  }
  return null;
}
