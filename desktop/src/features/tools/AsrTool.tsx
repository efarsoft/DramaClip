/** 工具二：语音文件转文字（纯 ASR，无 OCR）。没有画面可播，逐句时间轴只读。 */
import { SoundOutlined } from '@ant-design/icons';
import { App as AntdApp, Button } from 'antd';
import type { ToolsExtractPayload } from '@dramaclip/protocol';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { pickAudioFile, toolsApi } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { CopyResultPanel } from './CopyResultPanel';
import { JobStatus, SourcePicker } from './toolInputs';
import { baseNameOf, type ToolArtifact } from './toolShared';
import { useToolJobPoll } from './useToolJobPoll';

export function AsrTool({
  onSendToTts,
  onArtifact,
}: {
  readonly onSendToTts: (text: string, sourceName: string) => void;
  readonly onArtifact: (artifact: Omit<ToolArtifact, 'id' | 'createdAt'>) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const poll = useToolJobPoll();
  const [audioPath, setAudioPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [failReason, setFailReason] = useState('');
  const [result, setResult] = useState<ToolsExtractPayload | null>(null);

  const onPick = (): void => {
    void pickAudioFile().then((picked) => {
      if (picked) setAudioPath(picked);
    });
  };

  const onStart = (): void => {
    if (audioPath === '') {
      message.warning('先选择音频文件');
      return;
    }
    setBusy(true);
    setResult(null);
    setFailReason('');
    void toolsApi
      .asrStart(audioPath)
      .then((started) => {
        poll.start(started.job_id, (detail) => {
          setBusy(false);
          if (detail.status === 'completed' && detail.result) {
            const payload = detail.result;
            setResult(payload);
            onArtifact({
              kind: 'audio',
              sourceName: baseNameOf(audioPath),
              meta: `${String(payload.chars)} 字 · 音频 ${String(payload.duration_s)} 秒`,
              text: payload.text,
              srtPath: payload.srt_path,
            });
          } else {
            setFailReason(detail.error ?? '转写失败');
          }
        });
      })
      .catch((error: unknown) => {
        setBusy(false);
        message.error(error instanceof Error ? error.message : String(error));
      });
  };

  return (
    <PageSection title="语音转文字" extra={<SoundOutlined style={{ color: tokens.textTertiary }} />}>
      <SourcePicker
        path={audioPath}
        placeholder="选择一个音频文件（mp3/wav/m4a 等，纯语音转写）"
        buttonLabel="选择音频"
        onPick={onPick}
      />
      <div style={{ marginTop: tokens.spaceSm }}>
        <Button type="primary" icon={<SoundOutlined />} loading={busy} onClick={onStart}>
          开始转写
        </Button>
      </div>
      <JobStatus busy={busy} failReason={failReason} runningHint="转写中，耗时与音频时长成正比" />
      {result !== null && (
        <div style={{ marginTop: tokens.spaceMd }}>
          <CopyResultPanel
            text={result.text}
            meta={`转写 ${String(result.chars)} 字 · 音频 ${String(result.duration_s)} 秒`}
            srtPath={result.srt_path}
            onSendToTts={(text) => { onSendToTts(text, baseNameOf(audioPath)); }}
          />
        </div>
      )}
    </PageSection>
  );
}
