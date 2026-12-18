/** 工具一：视频文案提取（ASR + 硬字幕 OCR 融合）。
 * 左栏选片与播放，右栏逐句核对——点某句播放器跳到该句起点；结果可改写、送配音、存 SRT。 */
import { DownloadOutlined, ProfileOutlined } from '@ant-design/icons';
import { App as AntdApp, Button, Empty } from 'antd';
import type { ToolsExtractPayload } from '@dramaclip/protocol';
import type { ReactElement } from 'react';
import { useRef, useState } from 'react';
import { pickVideoFile, toolsApi } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { CopyResultPanel } from './CopyResultPanel';
import { ExtractSourceCard } from './ExtractSourceCard';
import { extractOcrNotice } from './ocrReport';
import { RevealPathButton } from './RevealPathButton';
import { baseNameOf, saveSrtFile, stemOf, type ToolArtifact } from './toolShared';
import { useToolJobPoll } from './useToolJobPoll';

type ExtractStatus = 'idle' | 'queued' | 'running' | 'failed';

export function ExtractTool({
  onSendToTts,
  onArtifact,
}: {
  readonly onSendToTts: (text: string, sourceName: string) => void;
  readonly onArtifact: (artifact: Omit<ToolArtifact, 'id' | 'createdAt'>) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const poll = useToolJobPoll();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [videoPath, setVideoPath] = useState('');
  const [status, setStatus] = useState<ExtractStatus>('idle');
  const [failReason, setFailReason] = useState('');
  const [result, setResult] = useState<ToolsExtractPayload | null>(null);

  const busy = status === 'queued' || status === 'running';

  const onPick = (): void => {
    void pickVideoFile().then((picked) => {
      if (picked) setVideoPath(picked);
    });
  };

  const onExtract = (): void => {
    if (videoPath === '') {
      message.warning('先选择视频文件');
      return;
    }
    setResult(null);
    setFailReason('');
    setStatus('queued');
    void toolsApi
      .extractStart(videoPath)
      .then((started) => {
        poll.start(started.job_id, (detail) => {
          if (detail.status === 'completed' && detail.result) {
            const payload = detail.result;
            setStatus('idle');
            setResult(payload);
            onArtifact({
              kind: 'video',
              sourceName: baseNameOf(videoPath),
              meta: `${String(payload.chars)} 字 · ${String(payload.lines)} 行 · ${String(payload.duration_s)} 秒`,
              text: payload.text,
              srtPath: payload.srt_path,
            });
          } else {
            setStatus('failed');
            setFailReason(detail.error ?? '提取失败');
          }
        });
      })
      .catch((error: unknown) => {
        setStatus('idle');
        message.error(error instanceof Error ? error.message : String(error));
      });
  };

  const onSeek = (seconds: number): void => {
    const video = videoRef.current;
    if (video) video.currentTime = seconds;
  };

  const onDownloadSrt = (): void => {
    if (result === null) return;
    void saveSrtFile(result.srt_path, stemOf(videoPath))
      .then((saved) => {
        if (saved) message.success('SRT 已保存');
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : 'SRT 保存失败');
      });
  };

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(300px, 420px) minmax(0, 1fr)',
        gap: tokens.spaceLg,
        alignItems: 'start',
      }}
    >
      <ExtractSourceCard
        videoPath={videoPath}
        busy={busy}
        failReason={failReason}
        result={result}
        videoRef={videoRef}
        onPick={onPick}
        onExtract={onExtract}
      />

      <PageSection title="提取文案" extra={<ProfileOutlined style={{ color: tokens.textTertiary }} />}>
        {result === null ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="提取完成后，逐句文案出现在这里"
            style={{ paddingBlock: tokens.spaceLg }}
          />
        ) : (
          <CopyResultPanel
            text={result.text}
            meta={`提取 ${String(result.chars)} 字 · ${String(result.lines)} 行 · 视频 ${String(result.duration_s)} 秒`}
            srtPath={result.srt_path}
            notice={extractOcrNotice(result)}
            onSeek={onSeek}
            onSendToTts={(text) => {
              onSendToTts(text, stemOf(videoPath));
            }}
            srtAction={
              <Button size="small" icon={<DownloadOutlined />} onClick={onDownloadSrt}>
                保存 SRT
              </Button>
            }
          />
        )}
        {result !== null && (
          <div style={{ marginTop: tokens.spaceSm }}>
            <RevealPathButton path={result.txt_path} />
          </div>
        )}
      </PageSection>
    </div>
  );
}
