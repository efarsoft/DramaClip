/** 改名弹窗：只改称呼，不动音频。放在卡片外，免得每张卡都自带一层 Modal。 */
import { Input, Modal } from 'antd';
import { useEffect, useState, type ReactElement } from 'react';
import { tokens, layout } from '../../styles/theme';

export function RenameModal({
  open,
  name,
  onClose,
  onSubmit,
}: {
  open: boolean;
  name: string;
  onClose: () => void;
  onSubmit: (name: string) => void;
}): ReactElement {
  const [draft, setDraft] = useState(name);
  useEffect(() => {
    if (open) setDraft(name);
  }, [open, name]);
  const trimmed = draft.trim();
  return (
    <Modal
      open={open}
      title="改个名字"
      okText="保存"
      cancelText="取消"
      okButtonProps={{ disabled: trimmed === '' }}
      onCancel={onClose}
      onOk={() => {
        onSubmit(trimmed);
      }}
    >
      <Input
        value={draft}
        maxLength={40}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        style={{ marginTop: layout.stack.tight }}
      />
      <span
        style={{
          display: 'block',
          marginTop: tokens.spaceSm,
          fontSize: tokens.text.badge.size,
          color: tokens.textTertiary,
        }}
      >
        只是改名：声音不变，绑过它的项目跟着换称呼
      </span>
    </Modal>
  );
}
