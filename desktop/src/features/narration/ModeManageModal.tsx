/** 模式卡管理弹窗（0.2.9 A/C 批）：改卡名/副标题、调顺序、软下架、恢复默认；变体的
 *  新增/编辑/归档在下半区。
 *
 * 改动走服务端单源（modes.meta.* / modes.variant.*）：保存后刷新合并视图，网格、
 * AI 推荐、方案卡、作品标签下一帧全跟着变；历史方案行按模式 id 存，改名不影响老卡。
 * 软下架只是「不进选择网格与推荐」，不是删除——下线的模式历史方案照常出片。
 *
 * 上半区只列内置卡：变体卡跟在各自基础卡后面、不单独排序（基础卡拖到哪它跟到哪），
 * 混进草稿会把「行序=排序值」算错。
 */
import { App as AntdApp, Button, Input, Modal, Switch } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import type { ReactElement } from 'react';
import { StatusChip } from '../../components/StatusChip';
import { useModeCards, useModeMetaStore } from '../../components/modeMeta';
import { errorText } from '../engines/errorText';
import { modesApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { allLabelsValid, changedPatches, draftRows, moveRow } from './modeManage';
import type { ModeDraftRow } from './modeManage';
import { builtinCards } from './modeVariants';
import { VariantManagerPanel } from './VariantManager';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

function ManageRow({
  row,
  position,
  total,
  saving,
  onChange,
  onMove,
  onReset,
}: {
  row: ModeDraftRow;
  position: number;
  total: number;
  saving: boolean;
  onChange: (mode: string, patch: Partial<Pick<ModeDraftRow, 'label' | 'desc' | 'hidden'>>) => void;
  onMove: (mode: string, delta: number) => void;
  onReset: (mode: string) => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        paddingBlock: tokens.spaceXs,
        borderBottom: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      <span style={{ display: 'flex', flexDirection: 'column', flexShrink: 0 }}>
        <Button
          size="small"
          type="text"
          disabled={saving || position === 0}
          aria-label={`上移 ${row.label}`}
          onClick={() => {
            onMove(row.mode, -1);
          }}
        >
          ↑
        </Button>
        <Button
          size="small"
          type="text"
          disabled={saving || position === total - 1}
          aria-label={`下移 ${row.label}`}
          onClick={() => {
            onMove(row.mode, 1);
          }}
        >
          ↓
        </Button>
      </span>
      <Input
        size="small"
        style={{ width: 140, flexShrink: 0 }}
        maxLength={20}
        value={row.label}
        aria-label="模式名"
        disabled={saving}
        status={row.label.trim() === '' ? 'error' : undefined}
        onChange={(event) => {
          onChange(row.mode, { label: event.target.value });
        }}
      />
      <Input
        size="small"
        style={{ flex: 1, minWidth: 0 }}
        maxLength={60}
        value={row.desc}
        placeholder="副标题（可留空）"
        aria-label="副标题"
        disabled={saving}
        onChange={(event) => {
          onChange(row.mode, { desc: event.target.value });
        }}
      />
      {row.overridden && <StatusChip tone="info">已改</StatusChip>}
      {row.hidden && <StatusChip tone="warning">已隐藏</StatusChip>}
      <Switch
        size="small"
        disabled={saving}
        checked={!row.hidden}
        title="开=进选择网格；关=软下架（历史方案照常出片）"
        onChange={(visible) => {
          onChange(row.mode, { hidden: !visible });
        }}
      />
      <Button
        size="small"
        type="text"
        disabled={saving || !row.overridden}
        onClick={() => {
          onReset(row.mode);
        }}
      >
        恢复默认
      </Button>
    </div>
  );
}

export function ModeManageModal({ open, onClose }: { open: boolean; onClose: () => void }): ReactElement {
  const { message } = AntdApp.useApp();
  const cards = useModeCards();
  const builtin = useMemo(() => builtinCards(cards), [cards]);
  const [rows, setRows] = useState<ModeDraftRow[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) setRows(draftRows(builtin));
  }, [open, builtin]);

  const patches = changedPatches(builtin, rows);
  const canSave = allLabelsValid(rows) && patches.length > 0 && !saving;

  const save = (): void => {
    setSaving(true);
    const run = async (): Promise<void> => {
      for (const patch of patches) {
        await modesApi.update(patch);
      }
      await useModeMetaStore.getState().refresh();
      message.success(`已保存 ${String(patches.length)} 张卡`);
      onClose();
    };
    run()
      .catch((error: unknown) => {
        message.error(errorText(error, '保存失败'));
      })
      .finally(() => {
        setSaving(false);
      });
  };

  const resetRow = (mode: string): void => {
    setSaving(true);
    modesApi
      .reset(mode)
      .then(() => useModeMetaStore.getState().refresh())
      .then(() => {
        message.success('已恢复默认');
      })
      .catch((error: unknown) => {
        message.error(errorText(error, '恢复失败'));
      })
      .finally(() => {
        setSaving(false);
      });
  };

  return (
    <>
      <Modal
        title="管理模式卡"
        open={open}
        onCancel={() => {
          if (!saving) onClose();
        }}
        width={720}
        footer={
          <span style={{ display: 'flex', gap: tokens.spaceSm, justifyContent: 'flex-end' }}>
            <span style={{ ...META, color: tokens.textTertiary, marginRight: 'auto' }}>
              改名会同步到 AI 推荐与文案提示词；隐藏的模式不进选择网格（它的变体一并藏），历史方案照常出片
            </span>
            <Button
              size="small"
              onClick={() => {
                onClose();
              }}
            >
              关闭
            </Button>
            <Button size="small" type="primary" loading={saving} disabled={!canSave} onClick={save}>
              保存{patches.length > 0 ? `（${String(patches.length)} 处改动）` : ''}
            </Button>
          </span>
        }
      >
        <div>
          {rows.map((row, position) => (
            <ManageRow
              key={row.mode}
              row={row}
              position={position}
              total={rows.length}
              saving={saving}
              onChange={(mode, patch) => {
                setRows((prev) =>
                  prev.map((item) => (item.mode === mode ? { ...item, ...patch } : item)),
                );
              }}
              onMove={(mode, delta) => {
                setRows((prev) => moveRow(prev, mode, delta));
              }}
              onReset={resetRow}
            />
          ))}
        </div>
        <VariantManagerPanel />
      </Modal>
    </>
  );
}
