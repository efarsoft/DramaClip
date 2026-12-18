/** 在系统文件管理器中定位某个产物文件；路径为空时不渲染。 */
import { FolderOpenOutlined } from '@ant-design/icons';
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { revealInFolder } from '../../services/client';

export function RevealPathButton({
  path,
  label = '打开产物目录',
}: {
  readonly path: string | null | undefined;
  readonly label?: string;
}): ReactElement | null {
  const { message } = AntdApp.useApp();
  if (!path) return null;

  return (
    <Button
      size="small"
      type="text"
      icon={<FolderOpenOutlined />}
      onClick={() => {
        void revealInFolder(path).then((r) => {
          if (!r.ok) message.warning(r.reason);
        });
      }}
    >
      {label}
    </Button>
  );
}
