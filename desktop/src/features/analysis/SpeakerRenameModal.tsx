/** 批量改名（0.2.8 F 线）：把「角色A」一次叫成全剧通行的名字。
 *
 * 三步走成一步不动：**勾名字**（存草稿，不动映射）→ **看影响**（几集几句、会不会覆盖、
 * 会不会把同一集两个人并成一个）→ **应用**（一次原子落键）。台词原文与字幕全程不碰。
 */
import { App as AntdApp, Button, Input, Modal } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import type { ReactElement } from 'react';
import type { SpeakerRenamePreview } from '@dramaclip/protocol';
import { analysisApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { canApply, changesOf, reachText, rowsOf, summaryText } from './renameView';
import type { AliasRow } from './renameView';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

function AliasRowLine({
  row,
  onChange,
}: {
  row: AliasRow;
  onChange: (value: string) => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span
          style={{
            ...META,
            color: tokens.textSecondary,
            fontFamily: tokens.fontFamilyMono,
            width: 96,
            flexShrink: 0,
          }}
        >
          {row.label}
        </span>
        <Input
          size="small"
          style={{ width: 220 }}
          placeholder="全剧通行名字（留空=先不改）"
          value={row.draft}
          onChange={(event) => {
            onChange(event.target.value);
          }}
        />
        <span style={{ ...META, color: tokens.textTertiary }}>
          {reachText(row)}
          {row.current ? `（现在叫「${row.current}」）` : ''}
        </span>
      </div>
    </div>
  );
}

/** 三步按钮：存草稿 → 看影响 → 应用（没看过影响不许点应用）。 */
function RenameFooter({
  busy,
  applicable,
  onDraft,
  onPreview,
  onApply,
}: {
  busy: string | null;
  applicable: boolean;
  onDraft: () => void;
  onPreview: () => void;
  onApply: () => void;
}): ReactElement[] {
  return [
    <Button key="draft" size="small" loading={busy === 'draft'} onClick={onDraft}>
      存草稿
    </Button>,
    <Button key="preview" size="small" loading={busy === 'preview'} onClick={onPreview}>
      看影响
    </Button>,
    <Button
      key="apply"
      size="small"
      type="primary"
      disabled={!applicable}
      loading={busy === 'apply'}
      onClick={onApply}
    >
      应用
    </Button>,
  ];
}

/** 影响区：总句数一句话 + 服务端给的告警逐条列（并人、覆盖、没出现）。 */
function PreviewBlock({ preview }: { preview: SpeakerRenamePreview }): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
      <span style={{ ...META, color: tokens.textSecondary }}>{summaryText(preview)}</span>
      {preview.warnings.map((warning) => (
        <span key={warning} style={{ ...META, color: tokens.colorWarning }}>
          {warning}
        </span>
      ))}
    </div>
  );
}

export function SpeakerRenameModal({
  open,
  projectId,
  onClose,
  onApplied,
}: {
  open: boolean;
  projectId: string;
  onClose: () => void;
  /** 应用成功后刷新映射（父层重新读 analysis.speaker_mapping）。 */
  onApplied: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [rows, setRows] = useState<AliasRow[]>([]);
  const [preview, setPreview] = useState<SpeakerRenamePreview | null>(null);
  const [busy, setBusy] = useState<'load' | 'draft' | 'preview' | 'apply' | null>(null);

  const load = useCallback(async (): Promise<void> => {
    setBusy('load');
    try {
      const res = await analysisApi.speakerAliasTable(projectId);
      setRows(rowsOf(res.inventory, res.aliases));
      setPreview(null);
    } catch (error) {
      message.error(`读不到角色清单：${String(error)}`);
    } finally {
      setBusy(null);
    }
  }, [projectId, message]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const changes = changesOf(rows);
  const nothing = Object.keys(changes).length === 0;

  const saveDraft = async (): Promise<void> => {
    if (nothing) return;
    setBusy('draft');
    try {
      const res = await analysisApi.speakerAliasTable(projectId, changes);
      setRows(rowsOf(res.inventory, res.aliases));
      message.success('术语表已存——还没改任何称呼，看影响后再应用');
    } catch (error) {
      message.error(`术语表没存上：${String(error)}`);
    } finally {
      setBusy(null);
    }
  };

  const runPreview = async (): Promise<void> => {
    if (nothing) return;
    setBusy('preview');
    try {
      setPreview(await analysisApi.speakerRenamePreview(projectId, changes));
    } catch (error) {
      message.error(`算不出影响：${String(error)}`);
    } finally {
      setBusy(null);
    }
  };

  const runApply = async (): Promise<void> => {
    if (nothing) return;
    setBusy('apply');
    try {
      const res = await analysisApi.speakerRenameApply(projectId, changes);
      message.success(`已改 ${String(res.keys)} 处称呼（${String(res.episodes.length)} 集）`);
      onApplied();
      onClose();
    } catch (error) {
      message.error(`改名没生效：${String(error)}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Modal
      open={open}
      title="批量改名（全剧）"
      width={720}
      onCancel={onClose}
      footer={
        <RenameFooter
          busy={busy}
          applicable={canApply(preview)}
          onDraft={() => {
            void saveDraft();
          }}
          onPreview={() => {
            void runPreview();
          }}
          onApply={() => {
            void runApply();
          }}
        />
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
        <span style={{ ...META, color: tokens.textTertiary }}>
          标签来自声纹聚类，跨集同一个「角色A」可能是不同的人——所以这里一次改一本剧里
          所有出现过这个标签的集，改完仍按集存。
        </span>
        {rows.length === 0 && (
          <span style={{ ...META, color: tokens.textSecondary }}>
            {busy === 'load' ? '正在读角色清单' : '还没有带说话人的转写：先跑一次分析'}
          </span>
        )}
        {rows.map((row) => (
          <AliasRowLine
            key={row.label}
            row={row}
            onChange={(value) => {
              setRows((prev) =>
                prev.map((item) => (item.label === row.label ? { ...item, draft: value } : item)),
              );
              setPreview(null);
            }}
          />
        ))}
        {preview !== null && <PreviewBlock preview={preview} />}
      </div>
    </Modal>
  );
}

