/** 手动勾选取材集弹窗：只列已完成分析的集，按集号双列展示。 */
import { Checkbox, Modal } from 'antd';
import { useState, type ReactElement } from 'react';
import type { Episode } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';

const metaStyle = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

export function EpisodeManualModal({
  open,
  episodes,
  selectedIds,
  disabled,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  episodes: readonly Episode[];
  selectedIds: readonly string[];
  disabled: boolean;
  onCancel: () => void;
  onConfirm: (ids: string[]) => void;
}): ReactElement {
  const [draftIds, setDraftIds] = useState<string[]>([...selectedIds]);
  // 每次打开都用父级当前选择重新初始化；Modal 关闭后组件仍可能保留上一次草稿。
  const [initializedFor, setInitializedFor] = useState<readonly string[] | null>(null);
  if (open && initializedFor !== selectedIds) {
    setInitializedFor(selectedIds);
    setDraftIds([...selectedIds]);
  }
  if (!open && initializedFor !== null) {
    setInitializedFor(null);
  }

  return (
    <Modal
      title="手动选择取材集"
      open={open}
      width={560}
      onCancel={onCancel}
      okText="确定"
      cancelText="取消"
      okButtonProps={{ disabled: disabled || draftIds.length === 0 }}
      onOk={() => {
        onConfirm(draftIds);
      }}
    >
      <div style={{ marginBottom: tokens.spaceSm, ...metaStyle, color: tokens.textTertiary }}>
        仅展示已完成分析的 {String(episodes.length)} 集；按集号顺序取材。
      </div>
      <Checkbox.Group
        value={draftIds}
        onChange={(values) => {
          setDraftIds(values.map(String));
        }}
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
          gap: tokens.spaceXs,
          maxHeight: 320,
          overflowY: 'auto',
        }}
        options={episodes.map((episode) => ({
          value: episode.id,
          label: `第 ${String(episode.episode_number)} 集${episode.name ? ` · ${episode.name}` : ''}`,
          disabled,
        }))}
      />
    </Modal>
  );
}
