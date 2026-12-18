/** 提示词编辑弹窗：大尺寸 textarea + 字数 + 填回默认草稿；保存动作由父级执行。
 *
 * 「填入默认草稿」只是把内置默认灌进编辑区，仍需点保存才生效；它和详情页的
 * 「重置」（直接清除覆盖并保存）是两件事，文案必须区分。有未保存改动时关闭要确认，
 * 避免误点遮罩/取消把长提示词草稿丢掉。
 */
import { UndoOutlined } from '@ant-design/icons';
import { Alert, App as AntdApp, Button, Input, Modal } from 'antd';
import type { ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';

export function PromptEditor({
  editing,
  draft,
  saving,
  saveError,
  onDraft,
  onSave,
  onClose,
}: {
  editing: PromptInfo | null;
  draft: string;
  saving: boolean;
  saveError: string | null;
  onDraft: (text: string) => void;
  onSave: () => void;
  onClose: () => void;
}): ReactElement {
  const { modal } = AntdApp.useApp();
  const dirty = editing !== null && draft !== editing.current;

  const requestClose = (): void => {
    if (!dirty) {
      onClose();
      return;
    }
    modal.confirm({
      title: '放弃未保存的修改？',
      content: '当前编辑内容尚未保存，关闭后这些改动会丢失。',
      okText: '放弃修改',
      cancelText: '继续编辑',
      okButtonProps: { danger: true },
      onOk: onClose,
    });
  };

  return (
    <Modal
      title={`编辑 · ${editing?.title ?? ''}`}
      open={editing !== null}
      width="min(960px, 92vw)"
      okText="保存"
      cancelText="取消"
      okButtonProps={{ disabled: !dirty }}
      confirmLoading={saving}
      onOk={onSave}
      onCancel={requestClose}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
        <SaveFailureBanner saveError={saveError} />
        <div
          style={{
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
            color: tokens.textTertiary,
          }}
        >
          {editing?.description ?? ''}
        </div>
        <Input.TextArea
          value={draft}
          onChange={(event) => {
            onDraft(event.target.value);
          }}
          autoSize={{ minRows: 18, maxRows: 28 }}
          style={{
            fontFamily: tokens.fontFamilyMono,
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
          }}
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
          <Button
            icon={<UndoOutlined />}
            disabled={editing === null || draft === editing.default}
            onClick={() => {
              if (editing !== null) onDraft(editing.default);
            }}
          >
            填入默认草稿
          </Button>
          <span
            style={{
              marginLeft: 'auto',
              fontFamily: tokens.fontFamilyMono,
              fontSize: tokens.text.badge.size,
              color: tokens.textTertiary,
            }}
          >
            {String(draft.length)} 字
          </span>
        </div>
      </div>
    </Modal>
  );
}

/** 保存失败横幅：原文常驻到下一次动作，草稿不丢的后果说在原地（卷二 P-A）。 */
function SaveFailureBanner({ saveError }: { saveError: string | null }): ReactElement | null {
  if (saveError === null) return null;
  return (
    <Alert
      type="error"
      showIcon
      title={`保存失败：${saveError}`}
      description="草稿仍在编辑框里，重试不会丢内容；本次修改尚未生效。"
    />
  );
}
