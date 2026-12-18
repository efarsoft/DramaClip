/** 产物行右侧动作：配音播放 / SRT 另存 / 文案送配音 / 在文件夹中定位。 */
import { DownloadOutlined, FolderOpenOutlined } from '@ant-design/icons';
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { mediaUrl, revealInFolder } from '../../services/client';
import { saveSrtFile, stemOf, type ToolArtifact } from './toolShared';

export function ArtifactActions({
  artifact,
  onSendText,
}: {
  readonly artifact: ToolArtifact;
  readonly onSendText: (text: string, sourceName: string) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const text = artifact.text;

  const reveal = (path: string): void => {
    void revealInFolder(path).then((r) => {
      if (!r.ok) message.warning(r.reason);
    });
  };

  const downloadSrt = (): void => {
    if (!artifact.srtPath) return;
    void saveSrtFile(artifact.srtPath, stemOf(artifact.sourceName))
      .then((saved) => {
        if (saved) message.success('SRT 已保存');
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : 'SRT 保存失败');
      });
  };

  const playAudio = (): void => {
    if (!artifact.audioPath) return;
    new Audio(mediaUrl(artifact.audioPath)).play().catch(() => {
      message.warning('播放失败');
    });
  };

  return (
    <span style={{ flex: 'none', display: 'flex', gap: 6 }}>
      {artifact.kind === 'tts' ? (
        <Button size="small" onClick={playAudio}>
          播放
        </Button>
      ) : (
        <>
          {artifact.srtPath && (
            <Button size="small" icon={<DownloadOutlined />} onClick={downloadSrt}>
              SRT
            </Button>
          )}
          {text ? (
            <Button size="small" type="primary" ghost onClick={() => { onSendText(text, artifact.sourceName); }}>
              送配音
            </Button>
          ) : null}
        </>
      )}
      <Button
        size="small"
        type="text"
        icon={<FolderOpenOutlined />}
        aria-label="在文件夹中显示"
        onClick={() => {
          reveal(artifact.audioPath ?? artifact.srtPath ?? '');
        }}
      />
    </span>
  );
}
