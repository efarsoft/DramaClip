/** 变体管理（0.2.9 C 批）：「我的变体」清单 + 新增/编辑向导。
 *
 *  变体 = 基础模式 + 至少一条槽位文案覆盖，不改时间轴行为。清单与每张卡的出厂
 *  文本都来自服务端（modes.meta.list 的 variants / variant_bases）；保存后刷新合并
 *  视图，选模式网格里立刻多出一张卡。归档是软下架——卡不再可选，历史方案照常按名
 *  渲染。 */
import { Alert, App as AntdApp, Button, Input, Modal, Select } from 'antd';
import { useState } from 'react';
import type { ReactElement, ReactNode } from 'react';
import type { ModeVariantView, VariantBaseInfo } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { modeLabel, useModeMetaStore, useModeVariantBases, useModeVariants } from '../../components/modeMeta';
import { errorText } from '../engines/errorText';
import { modesVariantApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import {
  briefRowChanged,
  collectBriefs,
  newVariantDraft,
  variantDraftOf,
  variantProblem,
  VARIANT_DESC_MAX,
  VARIANT_LABEL_MAX,
} from './modeVariants';
import type { BriefDraftRow, VariantDraft } from './modeVariants';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

/** 自定义方案管理面板：模式管理弹窗与文案中心共用同一份编辑入口。 */
export function VariantManagerPanel({ showHint = true }: { showHint?: boolean }): ReactElement {
  const [editor, setEditor] = useState<{ target: ModeVariantView | null } | undefined>(undefined);
  return (
    <div style={{ display: 'grid', gap: tokens.spaceMd }}>
      {showHint && (
        <Alert
          type="info"
          showIcon
          title="自定义方案只覆盖槽位 brief"
          description="优先级：变体 brief > 全局提示词 > 代码默认。保存后只影响新生成或重掷的方案；已生成方案不会自动改稿。"
        />
      )}
      <VariantSection
        onEdit={(target) => {
          setEditor({ target });
        }}
      />
      {editor !== undefined && (
        <VariantEditorModal
          key={editor.target?.mode ?? 'new'}
          target={editor.target}
          onClose={() => {
            setEditor(undefined);
          }}
        />
      )}
    </div>
  );
}

/** 「我的变体」清单（含已归档）+ 新增入口。挂在管理弹窗的内置卡清单下面。 */
export function VariantSection({
  onEdit,
}: {
  /** 打开向导：null=新增；否则编辑这条。 */
  onEdit: (target: ModeVariantView | null) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const variants = useModeVariants();
  const [busy, setBusy] = useState('');

  const archive = (view: ModeVariantView): void => {
    setBusy(view.mode);
    modesVariantApi
      .archive({ mode: view.mode, archived: !view.archived })
      .then(() => useModeMetaStore.getState().refresh())
      .then(() => {
        message.success(view.archived ? '已恢复：卡回到选模式网格' : '已归档：卡不再可选，历史方案照常出片');
      })
      .catch((error: unknown) => {
        message.error(errorText(error, '操作失败'));
      })
      .finally(() => {
        setBusy('');
      });
  };

  return (
    <div style={{ marginTop: tokens.spaceLg }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <strong style={{ color: tokens.textPrimary }}>我的变体</strong>
        <span style={{ ...META, color: tokens.textTertiary, flex: 1, minWidth: 0 }}>
          基于一个内置模式，改它「每个槽写什么」；保存后下一次生成/重掷生效
        </span>
        <Button
          size="small"
          type="primary"
          onClick={() => {
            onEdit(null);
          }}
        >
          新增变体
        </Button>
      </div>
      {variants.length === 0 && (
        <div style={{ ...META, color: tokens.textTertiary, paddingBlock: tokens.spaceSm }}>
          还没有变体。想让某个模式的钩子更狠、收尾更短，造一张它自己的卡，不动原来的。
        </div>
      )}
      {variants.map((view) => (
        <div
          key={view.mode}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: tokens.spaceSm,
            paddingBlock: tokens.spaceXs,
            borderBottom: `1px solid ${tokens.borderSecondary}`,
          }}
        >
          <span style={{ width: 140, flexShrink: 0, color: tokens.textPrimary }} title={view.desc}>
            {view.label}
          </span>
          <span style={{ ...META, color: tokens.textTertiary, flex: 1, minWidth: 0 }}>
            基于：{modeLabel(view.base)} · 改了 {String(Object.keys(view.briefs).length)} 条槽位文案
          </span>
          {view.archived && <StatusChip tone="warning">已归档</StatusChip>}
          <span style={{ display: 'flex', gap: tokens.spaceXs, marginLeft: 'auto' }}>
            <Button
              size="small"
              disabled={busy !== ''}
              onClick={() => {
                onEdit(view);
              }}
            >
              编辑
            </Button>
            <Button
              size="small"
              type="text"
              disabled={busy !== ''}
              loading={busy === view.mode}
              onClick={() => {
                archive(view);
              }}
            >
              {view.archived ? '恢复' : '归档'}
            </Button>
          </span>
        </div>
      ))}
    </div>
  );
}

function VariantEditorFooter({
  editing,
  saving,
  problem,
  changedCount,
  onCancel,
  onSave,
}: {
  editing: boolean;
  saving: boolean;
  problem: string;
  changedCount: number;
  onCancel: () => void;
  onSave: () => void;
}): ReactElement {
  return (
    <span style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'center', justifyContent: 'flex-end' }}>
      <span style={{ ...META, color: changedCount > 0 ? tokens.textTertiary : tokens.colorWarning, marginRight: 'auto' }}>
        {problem !== '' ? problem : `已改 ${String(changedCount)} 条槽位文案`}
      </span>
      <Button size="small" onClick={onCancel}>取消</Button>
      <Button size="small" type="primary" loading={saving} disabled={problem !== ''} onClick={onSave}>
        {editing ? '保存' : '建卡'}
      </Button>
    </span>
  );
}

function VariantMetaFields({
  draft,
  bases,
  editing,
  saving,
  onBase,
  onLabel,
  onDesc,
}: {
  draft: VariantDraft;
  bases: readonly VariantBaseInfo[];
  editing: boolean;
  saving: boolean;
  onBase: (base: string) => void;
  onLabel: (label: string) => void;
  onDesc: (desc: string) => void;
}): ReactElement {
  return (
    <>
      <FieldRow label="基础模式">
        <Select
          size="small"
          style={{ width: 200 }}
          disabled={editing || saving}
          value={draft.base === '' ? undefined : draft.base}
          placeholder="选一个内置模式"
          options={bases.map((item) => ({ value: item.mode, label: modeLabel(item.mode) }))}
          onChange={onBase}
        />
        {editing && (
          <span style={{ ...META, color: tokens.textTertiary }}>
            变体不换基础模式——换基础模式等于另一张卡，请新建
          </span>
        )}
      </FieldRow>
      <FieldRow label="名字">
        <Input
          size="small"
          style={{ width: 240 }}
          maxLength={VARIANT_LABEL_MAX}
          value={draft.label}
          aria-label="变体名字"
          placeholder="如：片头·悬念加强版"
          disabled={saving}
          onChange={(event) => {
            onLabel(event.target.value);
          }}
        />
      </FieldRow>
      <FieldRow label="副标题">
        <Input
          size="small"
          style={{ flex: 1, minWidth: 0 }}
          maxLength={VARIANT_DESC_MAX}
          value={draft.desc}
          aria-label="变体副标题"
          placeholder="它替用户解决什么（可留空）"
          disabled={saving}
          onChange={(event) => {
            onDesc(event.target.value);
          }}
        />
      </FieldRow>
    </>
  );
}

/** 新增/编辑向导：选基础模式 → 起名 → 逐张卡改槽位文案。 */
export function VariantEditorModal({
  target,
  onClose,
}: {
  /** null=新增；否则编辑这条。每次打开都重新挂载（父组件按 key 渲染）。 */
  target: ModeVariantView | null;
  onClose: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const bases = useModeVariantBases();
  const editing = target !== null;
  const [draft, setDraft] = useState<VariantDraft>(() =>
    target === null ? newVariantDraft('', bases) : variantDraftOf(target, bases),
  );
  const [saving, setSaving] = useState(false);
  const problem = variantProblem(draft);
  // collectBriefs 返回的是对象：条数要数键，不能取 .length（Record 上取 .length 是 undefined）
  const changedCount = Object.keys(collectBriefs(draft.briefs)).length;

  const save = (): void => {
    if (problem !== '') return;
    setSaving(true);
    const briefs = collectBriefs(draft.briefs);
    const request =
      draft.mode === null
        ? modesVariantApi.create({ base: draft.base, label: draft.label.trim(), desc: draft.desc.trim(), briefs })
        : modesVariantApi.update({ mode: draft.mode, label: draft.label.trim(), desc: draft.desc.trim(), briefs });
    request
      .then(() => useModeMetaStore.getState().refresh())
      .then(() => {
        message.success(draft.mode === null ? `已新增「${draft.label.trim()}」，选模式网格里可以勾了` : '已保存');
        onClose();
      })
      .catch((error: unknown) => {
        message.error(errorText(error, '保存失败'));
      })
      .finally(() => {
        setSaving(false);
      });
  };

  const setBrief = (key: string, text: string): void => {
    setDraft((prev) => ({
      ...prev,
      briefs: prev.briefs.map((item) => (item.key === key ? { ...item, text } : item)),
    }));
  };

  return (
    <Modal
      title={editing ? `编辑变体：${draft.label}` : '新增变体'}
      open
      onCancel={() => {
        if (!saving) onClose();
      }}
      width={720}
      footer={
        <VariantEditorFooter
          editing={editing}
          saving={saving}
          problem={problem}
          changedCount={changedCount}
          onCancel={onClose}
          onSave={save}
        />
      }
    >
      <VariantMetaFields
        draft={draft}
        bases={bases}
        editing={editing}
        saving={saving}
        onBase={(base) => {
          setDraft((prev) => ({ ...newVariantDraft(base, bases), label: prev.label, desc: prev.desc }));
        }}
        onLabel={(label) => {
          setDraft((prev) => ({ ...prev, label }));
        }}
        onDesc={(desc) => {
          setDraft((prev) => ({ ...prev, desc }));
        }}
      />
      <div style={{ ...META, color: tokens.textTertiary, marginBlock: tokens.spaceSm }}>
        槽位文案：下面每张卡是这个模式「每个槽写什么」的出厂要求，想改哪条改哪条；清空=回到出厂文本
      </div>
      {draft.briefs.map((row) => (
        <BriefRow
          key={row.key}
          row={row}
          disabled={saving}
          onChange={(text) => {
            setBrief(row.key, text);
          }}
        />
      ))}
    </Modal>
  );
}

function FieldRow({ label, children }: { label: string; children: ReactNode }): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginBlock: tokens.spaceXs }}>
      <span style={{ width: 72, flexShrink: 0, ...META, color: tokens.textTertiary }}>{label}</span>
      {children}
    </div>
  );
}

function BriefRow({
  row,
  disabled,
  onChange,
}: {
  row: BriefDraftRow;
  disabled: boolean;
  onChange: (text: string) => void;
}): ReactElement {
  const changed = briefRowChanged(row);
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceXs,
        paddingBlock: tokens.spaceXs,
        borderBottom: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      <span style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={{ color: tokens.textPrimary }}>{row.title}</span>
        <StatusChip tone={changed ? 'info' : 'none'}>{changed ? '已改' : '出厂'}</StatusChip>
        {changed && (
          <Button
            size="small"
            type="text"
            disabled={disabled}
            onClick={() => {
              onChange(row.defaultText);
            }}
          >
            恢复出厂文本
          </Button>
        )}
      </span>
      <Input.TextArea
        autoSize={{ minRows: 2, maxRows: 8 }}
        value={row.text}
        aria-label={`${row.title}槽位文案`}
        placeholder={row.defaultText}
        disabled={disabled}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    </div>
  );
}
