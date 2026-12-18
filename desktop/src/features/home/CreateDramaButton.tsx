/** 新建剧按钮：侧边栏与首页空态复用同一创建流程。 */
import { FolderAddOutlined, PlusOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import type { ReactElement } from 'react';
import { useCreateDrama } from './useCreateDrama';

export function CreateDramaButton({
  variant = 'page',
  label = '导入新剧',
}: {
  variant?: 'page' | 'sidebar';
  label?: string;
}): ReactElement {
  const { creating, onCreate } = useCreateDrama();
  if (variant === 'sidebar') {
    return (
      <Button
        type="primary"
        className="dc-side-create"
        icon={<PlusOutlined />}
        loading={creating}
        disabled={creating}
        onClick={onCreate}
      >
        <span className="dc-btn-label">{label}</span>
      </Button>
    );
  }
  return (
    <Button type="primary" icon={<FolderAddOutlined />} loading={creating} disabled={creating} onClick={onCreate}>
      {label}
    </Button>
  );
}
