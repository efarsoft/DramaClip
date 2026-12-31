/** AI 备选封面：读取清单、展示两版候选并写回选用结果。
 *  默认封面仍是真实帧 + 标题字层；选用只更新成片旁发布物料里的 ai_covers，不替换默认封面。 */
import { Button } from 'antd';
import { useEffect, useState, type ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import type { AiCoverCandidate, AiCoversManifest } from '../../services/client';
import { exportApi, mediaUrl } from '../../services/client';
import { tokens } from '../../styles/theme';
import { errorText } from '../engines/errorText';

const CANDIDATE_LABELS: Record<string, string> = {
  clean: '去字扩图',
  poster: '备选构图',
};

function CandidateCard({
  candidate,
  selected,
  busy,
  onSelect,
  onClear,
}: {
  candidate: AiCoverCandidate;
  selected: boolean;
  busy: boolean;
  onSelect: () => void;
  onClear: () => void;
}): ReactElement {
  const label = CANDIDATE_LABELS[candidate.id] ?? candidate.id;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, width: 132 }}>
      <img
        src={mediaUrl(candidate.path)}
        alt={`AI 候选封面 ${label}`}
        style={{
          width: 132,
          aspectRatio: '9 / 16',
          objectFit: 'cover',
          display: 'block',
          borderRadius: tokens.radiusThumb,
          border: `1px solid ${selected ? tokens.colorPrimary : tokens.borderSecondary}`,
        }}
      />
      <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: selected ? tokens.colorPrimary : tokens.textSecondary }}>
        {selected ? `${label}（已选用）` : label}
      </div>
      <Button size="small" type={selected ? 'default' : 'primary'} loading={busy} onClick={selected ? onClear : onSelect}>
        {selected ? '取消选用' : '选为发布封面'}
      </Button>
    </div>
  );
}

function ManifestBody({
  manifest,
  busyId,
  onSelect,
}: {
  manifest: AiCoversManifest;
  busyId: string | null;
  onSelect: (coverId: string) => void;
}): ReactElement {
  if (manifest.status !== 'ready') {
    return (
      <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        {manifest.reason ?? `AI 备选封面状态：${manifest.status}`}
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
      <div style={{ display: 'flex', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        {manifest.candidates.map((candidate) => (
          <CandidateCard
            key={candidate.id}
            candidate={candidate}
            selected={manifest.selected === candidate.id}
            busy={busyId === candidate.id || busyId === 'clear'}
            onSelect={() => { onSelect(candidate.id); }}
            onClear={() => { onSelect(''); }}
          />
        ))}
      </div>
      <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        默认封面仍为真实帧 + 标题字层；选用 AI 候选只写回发布物料，不替换默认封面。
      </div>
    </div>
  );
}

export function AiCoverSection({ exportId }: { exportId: string }): ReactElement {
  const [manifest, setManifest] = useState<AiCoversManifest | null>(null);
  const [failed, setFailed] = useState(false);
  const [failedReason, setFailedReason] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionError, setActionError] = useState('');
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (exportId === '') return;
    let active = true;
    setFailed(false);
    setFailedReason('');
    void exportApi.platformCovers(exportId, { action: 'ai_covers' })
      .then((result) => {
        if (active) setManifest(result.ai_covers ?? null);
      })
      .catch((error: unknown) => {
        if (active) {
          setFailed(true);
          setFailedReason(errorText(error, 'AI 备选封面读取失败'));
        }
      });
    return () => {
      active = false;
    };
  }, [exportId, tick]);

  const select = (coverId: string): void => {
    setBusyId(coverId === '' ? 'clear' : coverId);
    setActionError('');
    void exportApi.platformCovers(exportId, { action: 'select_ai_cover', coverId })
      .then((result) => {
        if (result.ai_covers !== undefined) setManifest(result.ai_covers);
      })
      .catch((error: unknown) => {
        setActionError(errorText(error, 'AI 封面选用失败'));
      })
      .finally(() => {
        setBusyId(null);
      });
  };

  return (
    <PageSection
      title="AI 备选封面（可选）"
      extra={<Button size="small" type="link" onClick={() => { setTick((value) => value + 1); }}>刷新 AI 封面</Button>}
      dense
    >
      {failed ? (
        <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.errorText }}>
          {`AI 备选封面读取失败${failedReason !== '' ? `：${failedReason}` : ''}`}
        </div>
      ) : manifest === null ? (
        <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
          正在读取 AI 备选封面
        </div>
      ) : (
        <ManifestBody manifest={manifest} busyId={busyId} onSelect={select} />
      )}
      {actionError !== '' && (
        <div style={{ marginTop: tokens.spaceXs, fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.errorText }}>
          {actionError}
        </div>
      )}
    </PageSection>
  );
}
