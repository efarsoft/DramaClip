/** 出片模板管理：「我的出片模板」清单 + 新建/编辑向导 + 套用/恢复出厂。
 *
 *  一张出片模板 = 基础模式 + 至少一项（槽位文案覆盖或出片参数）。清单与每张卡的出厂
 *  文本都来自服务端（modes.meta.list）；保存后刷新合并视图，预设网格里立刻多出一张卡。
 *  套用把出片参数写进全局配置（Path①），可随时恢复出厂。归档是软下架——卡不再可选，
 *  历史方案照常按名渲染。 */
import { Alert, App as AntdApp, Button, Input, Modal, Select } from 'antd';
import { useRef, useState } from 'react';
import type { Dispatch, ReactElement, ReactNode, SetStateAction } from 'react';
import type { ModeTemplateView, PromoTask } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import {
  modeLabel,
  useBuiltinTemplates,
  useModeCards,
  useModeMetaStore,
  useModeTemplateBases,
  useModeTemplates,
} from '../../components/modeMeta';
import { errorText } from '../engines/errorText';
import { modesTemplateApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import {
  briefRowChanged,
  builtinCards,
  changedTotal,
  newTemplateDraft,
  PROMO_TASK_OPTIONS,
  templateDraftOf,
  templatePayload,
  templateProblem,
  TEMPLATE_DESC_MAX,
  TEMPLATE_LABEL_MAX,
} from './modeTemplates';
import type { BriefDraftRow, TemplateDraft } from './modeTemplates';
import { TemplateParamsFields } from './TemplateParamsFields';
import { TemplatePolicyFields } from './TemplatePolicyFields';
import { downloadTemplatePayload, readTemplateFile } from './templateTransfer';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

/** 自定义方案管理面板：模式管理弹窗与文案中心共用同一份编辑入口。 */
interface EditorState {
  target: ModeTemplateView | null;
  copyFrom?: ModeTemplateView;
}

export function TemplateManagerPanel({ showHint = true }: { showHint?: boolean }): ReactElement {
  const [editor, setEditor] = useState<EditorState | undefined>(undefined);
  return (
    <div style={{ display: 'grid', gap: tokens.spaceMd }}>
      {showHint && (
        <Alert
          type="info"
          showIcon
          title="出片模板：改槽位文案 + 配出片参数"
          description="文案优先级：模板 brief > 全局提示词 > 代码默认；保存后只影响新生成或重掷的方案，已生成方案不会自动改稿。出片参数在点「套用」时写入全局，可「恢复出厂」回退。"
        />
      )}
      <BuiltinTemplateSection
        onCopy={(copyFrom) => {
          setEditor({ target: null, copyFrom });
        }}
      />
      <TemplateSection
        onEdit={(target) => {
          setEditor({ target });
        }}
        onCopy={(copyFrom) => {
          setEditor({ target: null, copyFrom });
        }}
      />
      {editor !== undefined && (
        <TemplateEditorModal
          key={editor.target?.mode ?? editor.copyFrom?.mode ?? 'new'}
          target={editor.target}
          copyFrom={editor.copyFrom ?? null}
          onClose={() => {
            setEditor(undefined);
          }}
        />
      )}
    </div>
  );
}

/** 出厂内置模板：列出内置身份模板与内置模板卡，供「复制做起点」。 */
function BuiltinTemplateSection({
  onCopy,
}: {
  onCopy: (view: ModeTemplateView) => void;
}): ReactElement | null {
  const templates = useBuiltinTemplates();
  if (templates.length === 0) return null;
  return (
    <details style={{ border: `1px solid ${tokens.borderSecondary}`, borderRadius: tokens.radiusThumb, padding: tokens.spaceSm }}>
      <summary style={{ cursor: 'pointer', ...META, color: tokens.textSecondary }}>
        内置模板（{String(templates.length)} 张，出厂不可改；可复制为我的模板再改）
      </summary>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: tokens.spaceXs, marginTop: tokens.spaceSm }}>
        {templates.map((view) => (
          <Button
            key={view.mode}
            size="small"
            onClick={() => {
              onCopy(view);
            }}
          >
            复制 {view.label}
          </Button>
        ))}
      </div>
    </details>
  );
}

/** 「我的模板」清单（含已归档）+ 新增/导入入口。挂在管理弹窗的内置卡清单下面。 */
export function TemplateSection({
  onEdit,
  onCopy,
}: {
  /** 打开向导：null=新增；否则编辑这条。 */
  onEdit: (target: ModeTemplateView | null) => void;
  /** 复制一条已有模板做起点。 */
  onCopy?: (view: ModeTemplateView) => void;
}): ReactElement {
  const { message, modal } = AntdApp.useApp();
  const templates = useModeTemplates();
  const [busy, setBusy] = useState('');
  const fileRef = useRef<HTMLInputElement | null>(null);

  const exportTemplate = (view: ModeTemplateView): void => {
    modesTemplateApi
      .exportTemplate(view.mode)
      .then((payload) => { downloadTemplatePayload(payload, view.label); })
      .catch((error: unknown) => { message.error(errorText(error, '导出失败')); });
  };

  const importFile = (file: File): void => {
    setBusy('import');
    readTemplateFile(file)
      .then((template) => modesTemplateApi.importTemplate(template))
      .then((res) => {
        message.success(`已导入模板：${res.mode}`);
        return useModeMetaStore.getState().refresh();
      })
      .catch((error: unknown) => { message.error(errorText(error, '导入失败')); })
      .finally(() => {
        setBusy('');
        if (fileRef.current) fileRef.current.value = '';
      });
  };

  const archive = (view: ModeTemplateView): void => {
    setBusy(view.mode);
    modesTemplateApi
      .archive({ mode: view.mode, archived: !view.archived })
      .then(() => useModeMetaStore.getState().refresh())
      .then(() => {
        message.success(view.archived ? '已恢复：模板回到模板网格' : '已归档：卡不再可选，历史方案照常出片');
      })
      .catch((error: unknown) => {
        message.error(errorText(error, '操作失败'));
      })
      .finally(() => {
        setBusy('');
      });
  };

  const apply = (view: ModeTemplateView): void => {
    const keys = Object.keys(view.params);
    modal.confirm({
      title: `套用「${view.label}」到全局出片配置？`,
      content: `将改动 ${String(keys.length)} 项全局配置（${keys.join('、')}）。这是本机全局设置，会影响其它剧的出片；可随时点「恢复出厂」回退。`,
      okText: '套用',
      cancelText: '取消',
      onOk: () =>
        modesTemplateApi
          .apply(view.mode)
          .then((res) => {
            message.success(`已套用，改动 ${String(res.applied.length)} 项全局配置`);
          })
          .catch((error: unknown) => {
            message.error(errorText(error, '套用失败'));
          }),
    });
  };

  const resetGlobal = (): void => {
    confirmResetGlobal(modal, message);
  };

  return (
    <div style={{ marginTop: tokens.spaceLg }}>
      <TemplateSectionHeader
        busy={busy !== ''}
        fileRef={fileRef}
        onFile={(file) => { importFile(file); }}
        onResetGlobal={resetGlobal}
        onNew={() => { onEdit(null); }}
      />
      {templates.length === 0 && (
        <div style={{ ...META, color: tokens.textTertiary, paddingBlock: tokens.spaceSm }}>
          还没有出片模板。复制一张内置模板，或新建一张，把槽位文案与出片参数固定下来，不动原来的。
        </div>
      )}
      {templates.map((view) => (
        <TemplateRow
          key={view.mode}
          view={view}
          busy={busy !== ''}
          archiving={busy === view.mode}
          onEdit={() => {
            onEdit(view);
          }}
          onCopy={() => {
            onCopy?.(view);
          }}
          onExport={() => {
            exportTemplate(view);
          }}
          onApply={() => {
            apply(view);
          }}
          onArchive={() => {
            archive(view);
          }}
        />
      ))}
    </div>
  );
}

function confirmResetGlobal(
  modal: ReturnType<typeof AntdApp.useApp>['modal'],
  message: ReturnType<typeof AntdApp.useApp>['message'],
): void {
  modal.confirm({
    title: '恢复出厂全局出片配置？',
    content: '把此前被出片模板改过的全局配置恢复出厂；没被模板动过的设置不受影响。',
    okText: '恢复',
    cancelText: '取消',
    onOk: () =>
      modesTemplateApi
        .resetGlobal()
        .then((res) => {
          message.success(
            res.restored.length === 0 ? '没有需要恢复的改动' : `已恢复 ${String(res.restored.length)} 项`,
          );
        })
        .catch((error: unknown) => {
          message.error(errorText(error, '恢复失败'));
        }),
  });
}

/** 「我的模板」标题行：导入 / 恢复出厂全局 / 新建。 */
function TemplateSectionHeader({
  busy,
  fileRef,
  onFile,
  onResetGlobal,
  onNew,
}: {
  busy: boolean;
  fileRef: React.RefObject<HTMLInputElement | null>;
  onFile: (file: File) => void;
  onResetGlobal: () => void;
  onNew: () => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
      <strong style={{ color: tokens.textPrimary }}>我的模板</strong>
      <span style={{ ...META, color: tokens.textTertiary, flex: 1, minWidth: 0 }}>
        复制内置模板或从空白起一张，改「每个槽写什么」与「按什么出片参数」；套用把参数写进全局，可恢复出厂
      </span>
      <input
        ref={fileRef}
        type="file"
        accept="application/json,.json"
        style={{ display: 'none' }}
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) onFile(file);
        }}
      />
      <Button size="small" disabled={busy} onClick={() => { fileRef.current?.click(); }}>
        导入
      </Button>
      <Button size="small" onClick={onResetGlobal}>
        恢复出厂全局
      </Button>
      <Button size="small" type="primary" onClick={onNew}>
        新建出片模板
      </Button>
    </div>
  );
}

/** 一行出片模板：名字 + 「基于谁/改了几项」摘要 + 套用/编辑/归档动作。 */
function TemplateRow({
  view,
  busy,
  archiving,
  onEdit,
  onCopy,
  onExport,
  onApply,
  onArchive,
}: {
  view: ModeTemplateView;
  busy: boolean;
  archiving: boolean;
  onEdit: () => void;
  onCopy: () => void;
  onExport: () => void;
  onApply: () => void;
  onArchive: () => void;
}): ReactElement {
  const briefCount = Object.keys(view.briefs).length;
  const paramCount = Object.keys(view.params).length;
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
      <span style={{ width: 140, flexShrink: 0, color: tokens.textPrimary }} title={view.desc}>
        {view.label}
      </span>
      <span style={{ ...META, color: tokens.textTertiary, flex: 1, minWidth: 0 }}>
        基于：{modeLabel(view.base)} · 改了 {String(briefCount)} 条槽位文案
        {paramCount > 0 && ` · ${String(paramCount)} 项出片参数`}
      </span>
      {view.archived && <StatusChip tone="warning">已归档</StatusChip>}
      <span style={{ display: 'flex', gap: tokens.spaceXs, marginLeft: 'auto' }}>
        {paramCount > 0 && (
          <Button size="small" disabled={busy} onClick={onApply}>
            套用
          </Button>
        )}
        <Button size="small" disabled={busy} onClick={onEdit}>
          编辑
        </Button>
        <Button size="small" disabled={busy} onClick={onCopy}>
          复制
        </Button>
        <Button size="small" disabled={busy} onClick={onExport}>
          导出
        </Button>
        <Button size="small" type="text" disabled={busy} loading={archiving} onClick={onArchive}>
          {view.archived ? '恢复' : '归档'}
        </Button>
      </span>
    </div>
  );
}

function TemplateEditorFooter({
  editing,
  saving,
  validating,
  validation,
  problem,
  changedCount,
  onCancel,
  onValidate,
  onSave,
}: {
  editing: boolean;
  saving: boolean;
  validating: boolean;
  validation: string;
  problem: string;
  changedCount: number;
  onCancel: () => void;
  onValidate: () => void;
  onSave: () => void;
}): ReactElement {
  return (
    <span style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'center', justifyContent: 'flex-end' }}>
      <span style={{ ...META, color: problem !== '' || validation !== '' ? tokens.colorWarning : tokens.textTertiary, marginRight: 'auto' }}>
        {problem !== '' ? problem : validation !== '' ? validation : `已改 ${String(changedCount)} 项（文案 / 参数 / 策略 / 质量）`}
      </span>
      <Button size="small" onClick={onCancel}>取消</Button>
      <Button size="small" loading={validating} disabled={problem !== ''} onClick={onValidate}>
        校验预览
      </Button>
      <Button size="small" type="primary" loading={saving} disabled={problem !== ''} onClick={onSave}>
        {editing ? '保存' : '建卡'}
      </Button>
    </span>
  );
}

function TemplateMetaFields({
  draft,
  baseOptions,
  editing,
  saving,
  onBase,
  onLabel,
  onDesc,
}: {
  draft: TemplateDraft;
  /** 全部内置卡与内置模板卡（合并后 raw_clip/剧本驱动也能只配出片参数当模板）。 */
  baseOptions: readonly { mode: string; label: string }[];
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
          aria-label="基础模式"
          value={draft.base === '' ? undefined : draft.base}
          placeholder="选一个内置模式"
          options={baseOptions.map((item) => ({ value: item.mode, label: item.label }))}
          onChange={onBase}
        />
        {editing && (
          <span style={{ ...META, color: tokens.textTertiary }}>
            出片模板不换基础模式——换基础模式等于另一张卡，请新建
          </span>
        )}
      </FieldRow>
      <FieldRow label="名字">
        <Input
          size="small"
          style={{ width: 240 }}
          maxLength={TEMPLATE_LABEL_MAX}
          value={draft.label}
          aria-label="模板名字"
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
          maxLength={TEMPLATE_DESC_MAX}
          value={draft.desc}
          aria-label="模板副标题"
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

function TemplateEditorFields({
  draft,
  setDraft,
  bases,
  baseOptions,
  editing,
  saving,
}: {
  draft: TemplateDraft;
  setDraft: Dispatch<SetStateAction<TemplateDraft>>;
  bases: ReturnType<typeof useModeTemplateBases>;
  baseOptions: readonly { mode: string; label: string }[];
  editing: boolean;
  saving: boolean;
}): ReactElement {
  const baseInfo = bases.find((item) => item.mode === draft.base);
  const setBrief = (key: string, text: string): void => {
    setDraft((prev) => ({
      ...prev,
      briefs: prev.briefs.map((item) => (item.key === key ? { ...item, text } : item)),
    }));
  };
  const setParam = (key: string, value: string): void => {
    setDraft((prev) => ({ ...prev, params: { ...prev.params, [key]: value } }));
  };
  const setPolicy = (key: string, value: string): void => {
    setDraft((prev) => ({ ...prev, policy: { ...prev.policy, [key]: value } }));
  };
  const setQuality = (patch: Partial<TemplateDraft['quality']>): void => {
    setDraft((prev) => ({ ...prev, quality: { ...prev.quality, ...patch } }));
  };
  const setPromoTasks = (tasks: PromoTask[]): void => {
    setDraft((prev) => ({ ...prev, promo_tasks: tasks }));
  };
  return (
    <>
      <TemplateMetaFields
        draft={draft}
        baseOptions={baseOptions}
        editing={editing}
        saving={saving}
        onBase={(base) => {
          setDraft((prev) => ({ ...newTemplateDraft(base, bases), label: prev.label, desc: prev.desc }));
        }}
        onLabel={(label) => { setDraft((prev) => ({ ...prev, label })); }}
        onDesc={(desc) => { setDraft((prev) => ({ ...prev, desc })); }}
      />
      <div style={{ ...META, color: tokens.textTertiary, marginBlock: tokens.spaceSm }}>
        出片参数：把「按什么出片参数」钉进这张卡（空=跟随默认）。套用后写全局配置，可随时恢复出厂。
      </div>
      <TemplateParamsFields value={draft.params} disabled={saving} onChange={setParam} />
      <TemplatePolicyFields
        baseInfo={baseInfo}
        policy={draft.policy}
        quality={draft.quality}
        disabled={saving}
        onPolicy={setPolicy}
        onHook={(value) => { setQuality({ hook_min_power: value }); }}
        onAdvisoryOff={(rules) => { setQuality({ advisory_off: rules }); }}
      />
      <PromoTasksField tasks={draft.promo_tasks} disabled={saving} onChange={setPromoTasks} />
      <div style={{ ...META, color: tokens.textTertiary, marginBlock: tokens.spaceSm }}>
        槽位文案：下面每张卡是这个模板「每个槽写什么」的出厂要求，想改哪条改哪条；清空=回到出厂文本
      </div>
      {draft.briefs.map((row) => (
        <BriefRow
          key={row.key}
          row={row}
          disabled={saving}
          onChange={(text) => { setBrief(row.key, text); }}
        />
      ))}
    </>
  );
}

type AppMessage = ReturnType<typeof AntdApp.useApp>['message'];

function saveDraftTemplate(
  draft: TemplateDraft,
  message: AppMessage,
  setSaving: (value: boolean) => void,
  onClose: () => void,
): void {
  setSaving(true);
  const { base, ...rest } = templatePayload(draft);
  const request =
    draft.mode === null
      ? modesTemplateApi.create({ base, ...rest })
      : modesTemplateApi.update({ mode: draft.mode, ...rest });
  request
    .then(() => useModeMetaStore.getState().refresh())
    .then(() => {
      message.success(draft.mode === null ? `已新增「${draft.label.trim()}」，模板网格里可以勾了` : '已保存');
      onClose();
    })
    .catch((error: unknown) => { message.error(errorText(error, '保存失败')); })
    .finally(() => { setSaving(false); });
}

function validateDraftTemplate(
  draft: TemplateDraft,
  message: AppMessage,
  setValidating: (value: boolean) => void,
  setValidation: (value: string) => void,
): void {
  setValidating(true);
  setValidation('');
  const { base, ...rest } = templatePayload(draft);
  modesTemplateApi
    .validateTemplate({
      template: { base, ...rest },
      ...(draft.mode === null ? {} : { mode: draft.mode }),
    })
    .then((res) => {
      setValidation(res.ok ? '校验通过：可保存' : res.problems.join('；'));
      if (res.ok) message.success('校验通过');
      else message.error(res.problems.join('；'));
    })
    .catch((error: unknown) => {
      const text = errorText(error, '校验失败');
      setValidation(text);
      message.error(text);
    })
    .finally(() => { setValidating(false); });
}

/** 新增/编辑向导：选基础模式 → 起名 → 逐张卡改槽位文案。 */
export function TemplateEditorModal({
  target,
  copyFrom = null,
  onClose,
}: {
  /** null=新增；否则编辑这条。每次打开都重新挂载（父组件按 key 渲染）。 */
  target: ModeTemplateView | null;
  /** 复制已有模板做起点（新建态，保存时走 create）。 */
  copyFrom?: ModeTemplateView | null;
  onClose: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const bases = useModeTemplateBases();
  const baseOptions = builtinCards(useModeCards()).map((card) => ({ mode: card.mode, label: card.label }));
  const editing = target !== null;
  const [draft, setDraft] = useState<TemplateDraft>(() => {
    if (target !== null) return templateDraftOf(target, bases);
    if (copyFrom !== null) {
      return { ...templateDraftOf(copyFrom, bases), mode: null, label: `${copyFrom.label}·副本` };
    }
    return newTemplateDraft('', bases);
  });
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState('');
  const problem = templateProblem(draft);
  const changedCount = changedTotal(draft);

  const save = (): void => {
    if (problem !== '') return;
    saveDraftTemplate(draft, message, setSaving, onClose);
  };

  const validateDraft = (): void => {
    if (problem !== '') return;
    validateDraftTemplate(draft, message, setValidating, setValidation);
  };

  return (
    <Modal
      title={
        editing
          ? `编辑出片模板：${draft.label}`
          : copyFrom !== null
            ? `复制出片模板：${copyFrom.label}`
            : '新建出片模板'
      }
      open
      onCancel={() => {
        if (!saving) onClose();
      }}
      width={720}
      footer={
        <TemplateEditorFooter
          editing={editing}
          saving={saving}
          validating={validating}
          validation={validation}
          problem={problem}
          changedCount={changedCount}
          onCancel={onClose}
          onValidate={validateDraft}
          onSave={save}
        />
      }
    >
      <TemplateEditorFields
        draft={draft}
        setDraft={setDraft}
        bases={bases}
        baseOptions={baseOptions}
        editing={editing}
        saving={saving}
      />
    </Modal>
  );
}

/** 交付形态默认多选（非 settings 键，落预设记录，生成时 seed）。内置与自定义共用。 */
export function PromoTasksField({
  tasks,
  disabled,
  onChange,
}: {
  tasks: readonly PromoTask[];
  disabled: boolean;
  onChange: (tasks: PromoTask[]) => void;
}): ReactElement {
  return (
    <>
      <div style={{ ...META, color: tokens.textTertiary, marginBlock: tokens.spaceSm }}>
        交付形态默认：选中这张模板生成时，底部形态先按这里勾的预选（仍可临时改）。
      </div>
      <Select
        size="small"
        mode="multiple"
        style={{ width: '100%', maxWidth: 360 }}
        disabled={disabled}
        aria-label="交付形态默认"
        placeholder="不指定（按上次选择）"
        value={[...tasks]}
        options={PROMO_TASK_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
        onChange={onChange}
      />
    </>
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
