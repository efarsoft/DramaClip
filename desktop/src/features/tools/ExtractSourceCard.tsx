/** 视频提取左栏：选片后即可预览、开始提取、作业状态与逐句跳转播放器。 */
import { FileSearchOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import type { ToolsExtractPayload } from '@dramaclip/protocol';
import type { RefObject } from 'react';
import type { ReactElement } from 'react';
import { mediaUrl } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { JobStatus, SourcePicker } from './toolInputs';

export function ExtractSourceCard({
  videoPath,
  busy,
  failReason,
  result,
  videoRef,
  onPick,
  onExtract,
}: {
  readonly videoPath: string;
  readonly busy: boolean;
  readonly failReason: string;
  readonly result: ToolsExtractPayload | null;
  readonly videoRef: RefObject<HTMLVideoElement | null>;
  readonly onPick: () => void;
  readonly onExtract: () => void;
}): ReactElement {
  return (
    <PageSection title="视频来源" extra={<FileSearchOutlined style={{ color: tokens.textTertiary }} />}>
      <SourcePicker
        path={videoPath}
        placeholder="选择一个视频文件（自动识别语音与硬字幕，输出全文与 SRT）"
        buttonLabel="选择视频"
        onPick={onPick}
      />
      <div style={{ marginTop: tokens.spaceSm }}>
        <Button type="primary" icon={<FileSearchOutlined />} loading={busy} onClick={onExtract} block>
          开始提取
        </Button>
      </div>
      <JobStatus
        busy={busy}
        failReason={failReason}
        runningHint="转写与硬字幕识别中，耗时与视频时长成正比；完成后文案出现在右侧"
      />
      {videoPath !== '' && (
        <video
          ref={videoRef}
          // 选中即播：提取前后是同一个源（后端 video_path 即原始路径）；
          // 优先用完成回执里的路径，兼容将来后端落转码副本的情况。
          src={mediaUrl(result?.video_path ?? videoPath)}
          controls
          preload="metadata"
          style={{
            width: '100%',
            maxHeight: 380,
            marginTop: tokens.spaceMd,
            borderRadius: tokens.radiusControl,
            background: tokens.posterBase,
          }}
        />
      )}
    </PageSection>
  );
}
