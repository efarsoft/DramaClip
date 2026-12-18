/** 选目录 → 建项目 → 进入剧空间的共享动作。 */
import { App as AntdApp } from 'antd';
import { useCallback, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createDramaFromFolder } from './createDrama';

export function useCreateDrama(): {
  creating: boolean;
  onCreate: () => void;
} {
  const navigate = useNavigate();
  const { message } = AntdApp.useApp();
  const [creating, setCreating] = useState(false);

  const onCreate = useCallback(() => {
    setCreating(true);
    createDramaFromFolder()
      .then((created) => {
        if (created === null) return;
        message.success(`已创建「${created.name}」`);
        void navigate(created.entryPath);
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        setCreating(false);
      });
  }, [message, navigate]);

  return { creating, onCreate };
}
