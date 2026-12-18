/** 工具箱底部：本次会话产物 + 服务端产物用量/清理。
 * 跨会话历史需要后端 tools.list（当前未提供），因此这里只列本次打开后的产物，
 * 不拿占位行冒充历史；旧文件可通过“打开目录”在文件夹中查看。 */
import { AudioOutlined, FileSearchOutlined, SoundOutlined } from '@ant-design/icons';
import { App as AntdApp, Button, Progress } from 'antd';
import type { ToolsUsageResult } from '@dramaclip/protocol';
import type { ReactElement } from 'react';
import { useCallback, useEffect, useState } from 'react';
import { toolsApi } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { ArtifactActions } from './ArtifactActions';
import { formatBytes, formatClock, type ToolArtifact, type ToolArtifactKind } from './toolShared';

const KIND_META: Record<ToolArtifactKind, { label: string; color: string; soft: string; icon: ReactElement }> = {
  video: { label: '视频提取', color: tokens.colorInfo, soft: tokens.accentSoft, icon: <FileSearchOutlined /> },
  audio: { label: '语音转文字', color: tokens.colorSuccess, soft: tokens.successSoft, icon: <SoundOutlined /> },
  tts: { label: '文字转语音', color: tokens.colorPrimary, soft: tokens.accentSoft, icon: <AudioOutlined /> },
};

function ArtifactRow({
  artifact,
  onSendText,
}: {
  readonly artifact: ToolArtifact;
  readonly onSendText: (text: string, sourceName: string) => void;
}): ReactElement {
  const kind = KIND_META[artifact.kind];

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceMd,
        padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
        borderBottom: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      <span
        style={{
          width: 32,
          height: 32,
          flex: 'none',
          display: 'grid',
          placeItems: 'center',
          borderRadius: tokens.radiusThumb,
          background: tokens.bgElevated,
          border: `1px solid ${tokens.borderSecondary}`,
          color: kind.color,
        }}
      >
        {kind.icon}
      </span>
      <span style={{ minWidth: 0, flex: 1 }}>
        <span
          style={{
            display: 'block',
            fontSize: tokens.text.meta.size,
            fontWeight: 600,
            color: tokens.textPrimary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {artifact.sourceName}
        </span>
        <span
          style={{
            display: 'block',
            marginTop: 2,
            fontSize: tokens.text.badge.size,
            color: tokens.textTertiary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {`${artifact.meta} · ${formatClock(artifact.createdAt)}`}
        </span>
      </span>
      <span
        style={{
          flex: 'none',
          fontSize: tokens.text.badge.size,
          fontWeight: 600,
          color: kind.color,
          background: kind.soft,
          borderRadius: tokens.radiusChip,
          padding: '2px 9px',
        }}
      >
        {kind.label}
      </span>
      <ArtifactActions artifact={artifact} onSendText={onSendText} />
    </div>
  );
}

function UsageBar(): ReactElement {
  const { message } = AntdApp.useApp();
  const [usage, setUsage] = useState<ToolsUsageResult | null>(null);
  const [cleaning, setCleaning] = useState(false);

  const refresh = useCallback(() => {
    void toolsApi
      .usage()
      .then(setUsage)
      .catch(() => {
        setUsage(null);
      });
  }, []);

  useEffect(refresh, [refresh]);

  const onCleanup = (): void => {
    setCleaning(true);
    void toolsApi
      .cleanup()
      .then((r) => {
        message.success(`已清理 ${String(r.removed)} 项，释放 ${formatBytes(r.freed_bytes)}`);
        refresh();
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : '清理失败');
      })
      .finally(() => {
        setCleaning(false);
      });
  };

  if (usage === null) return <></>;
  const percent = Math.min(100, Math.round((usage.bytes / usage.capacity_bytes) * 100));

  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceMd }}>
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary, whiteSpace: 'nowrap' }}>
        {`${formatBytes(usage.bytes)} / ${formatBytes(usage.capacity_bytes)}`}
      </span>
      <Progress
        percent={percent}
        size="small"
        style={{ width: 140, margin: 0 }}
        strokeColor={usage.over_capacity ? tokens.colorError : tokens.colorPrimary}
        showInfo={false}
      />
      <Button size="small" type="text" loading={cleaning} onClick={onCleanup}>
        清理过期产物
      </Button>
    </span>
  );
}

export function ArtifactPanel({
  artifacts,
  onSendText,
}: {
  readonly artifacts: readonly ToolArtifact[];
  readonly onSendText: (text: string, sourceName: string) => void;
}): ReactElement {
  return (
    <PageSection
      title="本次产物"
      subtitle="提取文案、SRT 与配音在本次打开期间集中可操作；服务端按 14 天 / 最多 200 个任务自动清理。"
      extra={<UsageBar />}
    >
      {artifacts.length === 0 ? (
        <div
          style={{
            border: `1px dashed ${tokens.borderSecondary}`,
            borderRadius: tokens.radiusControl,
            padding: `${tokens.spaceXl} ${tokens.spaceLg}`,
            textAlign: 'center',
            color: tokens.textTertiary,
            fontSize: tokens.text.meta.size,
          }}
        >
          本次还没有产物——完成一次视频提取、语音转写或配音后，会列在这里。
        </div>
      ) : (
        <div
          style={{
            border: `1px solid ${tokens.borderSecondary}`,
            borderRadius: tokens.radiusControl,
            overflow: 'hidden',
          }}
        >
          {artifacts.map((artifact) => (
            <ArtifactRow key={artifact.id} artifact={artifact} onSendText={onSendText} />
          ))}
        </div>
      )}
    </PageSection>
  );
}
