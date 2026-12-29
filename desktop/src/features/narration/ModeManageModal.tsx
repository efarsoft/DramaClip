/** 模式卡管理弹窗（0.2.9 A/C 批）：改卡名/副标题、调顺序、软下架、恢复默认；变体的
 *  新增/编辑/归档在下半区。
 *
 * 改动走服务端单源（modes.meta.* / modes.template.*）：保存后刷新合并视图，网格、
 * AI 推荐、方案卡、作品标签下一帧全跟着变；历史方案行按模式 id 存，改名不影响老卡。
 * 软下架只是「不进选择网格与推荐」，不是删除——下线的模式历史方案照常出片。
 *
 * 上半区只列内置卡：变体卡跟在各自基础卡后面、不单独排序（基础卡拖到哪它跟到哪），
 * 混进草稿会把「行序=排序值」算错。
 */
import { App as AntdApp, Button, Input, Modal, Switch } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import type { ReactElement } from 'react';
import type { ModeCardMeta, PromoTask } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { useModeCards, useModeMetaStore } from '../../components/modeMeta';
import { errorText } from '../engines/errorText';
import { modesApi, modesTemplateApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { allLabelsValid, changedPatches, draftRows, moveRow } from './modeManage';
import type { ModeDraftRow } from './modeManage';
import { builtinCards } from './modeTemplates';
import { TemplateParamsFields } from './TemplateParamsFields';
import { PromoTasksField, TemplateManagerPanel } from './TemplateManager';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

/** 行首的上移/下移按钮组（抽出来让 ManageRow 不越 120 行红线）。 */
function MoveButtons({
  mode,
  label,
  position,
  total,
  disabled,
  onMove,
}: {
  mode: string;
  label: string;
  position: number;
  total: number;
  disabled: boolean;
  onMove: (mode: string, delta: number) => void;
}): ReactElement {
  return (
    <span style={{ display: 'flex', flexDirection: 'column', flexShrink: 0 }}>
      <Button
        size="small"
        type="text"
        disabled={disabled || position === 0}
        aria-label={`上移 ${label}`}
        onClick={() => {
          onMove(mode, -1);
        }}
      >
        ↑
      </Button>
      <Button
        size="small"
        type="text"
        disabled={disabled || position === total - 1}
        aria-label={`下移 ${label}`}
        onClick={() => {
          onMove(mode, 1);
        }}
      >
        ↓
      </Button>
    </span>
  );
}

type AppApi = ReturnType<typeof AntdApp.useApp>;

/** 套用内置预设的确认流（抽出来让 ModeManageModal 不越 120 行红线）。 */
function confirmApplyBuiltin(
  modal: AppApi['modal'],
  cards: readonly ModeCardMeta[],
  mode: string,
  message: AppApi['message'],
): void {
  const card = cards.find((item) => item.mode === mode);
  const keys = Object.keys(card?.params ?? {});
  if (keys.length === 0) {
    message.info('这张内置模板还没绑定出片参数；先「配出片参数」并保存，再套用');
    return;
  }
  modal.confirm({
    title: '套用内置模板到全局出片配置？',
    content: `将改动 ${String(keys.length)} 项全局配置（${keys.join('、')}）。这是本机全局设置，会影响其它剧的出片；可随时「恢复出厂全局」回退（在下方我的模板区）。`,
    okText: '套用',
    cancelText: '取消',
    onOk: () =>
      modesTemplateApi
        .apply(mode)
        .then((res) => {
          message.success(`已套用，改动 ${String(res.applied.length)} 项全局配置`);
        })
        .catch((error: unknown) => {
          message.error(errorText(error, '套用失败'));
        }),
  });
}

function ManageRow({
  row,
  position,
  total,
  saving,
  onChange,
  onMove,
  onReset,
  onApply,
}: {
  row: ModeDraftRow;
  position: number;
  total: number;
  saving: boolean;
  onChange: (
    mode: string,
    patch: Partial<Pick<ModeDraftRow, 'label' | 'desc' | 'hidden' | 'params' | 'promo_tasks'>>,
  ) => void;
  onMove: (mode: string, delta: number) => void;
  onReset: (mode: string) => void;
  onApply: (mode: string) => void;
}): ReactElement {
  const [showParams, setShowParams] = useState(false);
  const paramCount = Object.keys(row.params).length;
  const setParam = (key: string, value: string): void => {
    onChange(row.mode, { params: { ...row.params, [key]: value } });
  };
  const setPromoTasks = (tasks: PromoTask[]): void => {
    onChange(row.mode, { promo_tasks: tasks });
  };
  return (
    <div style={{ borderBottom: `1px solid ${tokens.borderSecondary}`, paddingBlock: tokens.spaceXs }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <MoveButtons label={row.label} position={position} total={total} disabled={saving} onMove={onMove} mode={row.mode} />
        <Input
          size="small"
          style={{ width: 140, flexShrink: 0 }}
          maxLength={20}
          value={row.label}
          aria-label="模板名"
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
        {paramCount > 0 && <StatusChip tone="info">绑 {String(paramCount)} 项参数</StatusChip>}
        {row.hidden && <StatusChip tone="warning">已隐藏</StatusChip>}
        <Button
          size="small"
          type="text"
          onClick={() => {
            setShowParams((prev) => !prev);
          }}
        >
          {showParams ? '收起参数' : '配出片参数'}
        </Button>
        <Button
          size="small"
          disabled={saving}
          onClick={() => {
            onApply(row.mode);
          }}
        >
          套用
        </Button>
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
      {showParams && (
        <div style={{ paddingTop: tokens.spaceXs }}>
          <TemplateParamsFields value={row.params} disabled={saving} onChange={setParam} />
          <PromoTasksField tasks={row.promo_tasks} disabled={saving} onChange={setPromoTasks} />
        </div>
      )}
    </div>
  );
}

export function ModeManageModal({ open, onClose }: { open: boolean; onClose: () => void }): ReactElement {
  const { message, modal } = AntdApp.useApp();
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

  const applyPreset = (mode: string): void => {
    confirmApplyBuiltin(modal, cards, mode, message);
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
        title="管理出片模板"
        open={open}
        onCancel={() => {
          if (!saving) onClose();
        }}
        width={720}
        footer={
          <span style={{ display: 'flex', gap: tokens.spaceSm, justifyContent: 'flex-end' }}>
            <span style={{ ...META, color: tokens.textTertiary, marginRight: 'auto' }}>
              改名会同步到 AI 推荐与文案提示词；隐藏的内置模板不进选择网格（它的出片模板一并藏），历史方案照常出片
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
              onApply={applyPreset}
            />
          ))}
        </div>
        <TemplateManagerPanel />
      </Modal>
    </>
  );
}
