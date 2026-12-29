/** 方案另存为模板：把当前方案冻结的模板快照复制成一张新的用户模板。 */
import { App as AntdApp, Button, Input, Modal } from 'antd';
import { useState } from 'react';
import type { ReactElement } from 'react';
import { useModeMetaStore } from '../../components/modeMeta';
import { modesTemplateApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { errorText } from '../engines/errorText';

const META = { fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading } as const;

export function SaveTemplateButton({
  planId,
  label,
}: {
  planId: string;
  label: string;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [desc, setDesc] = useState('');
  const [saving, setSaving] = useState(false);

  const openModal = (): void => {
    setName(`${label}·我的模板`.slice(0, 20));
    setDesc('');
    setOpen(true);
  };

  const save = (): void => {
    if (name.trim() === '' || saving) return;
    setSaving(true);
    modesTemplateApi
      .fromPlan({ plan_id: planId, label: name.trim(), desc: desc.trim() })
      .then((res) => {
        message.success(`已另存为模板：${res.mode}`);
        return useModeMetaStore.getState().refresh();
      })
      .then(() => { setOpen(false); })
      .catch((error: unknown) => { message.error(errorText(error, '另存失败')); })
      .finally(() => { setSaving(false); });
  };

  return (
    <>
      <Button size="small" onClick={openModal}>
        另存为模板
      </Button>
      <Modal
        open={open}
        title="从方案另存为模板"
        okText="另存"
        cancelText="取消"
        confirmLoading={saving}
        onOk={save}
        onCancel={() => { if (!saving) setOpen(false); }}
      >
        <div style={{ display: 'grid', gap: tokens.spaceSm, paddingBlock: tokens.spaceSm }}>
          <span style={{ ...META, color: tokens.textTertiary }}>
            保存方案当前使用的模板覆盖（提示词 / 参数 / 策略 / 质量）为一张我的模板；
            内置基础模板没有任何覆盖时无法另存。
          </span>
          <Input
            value={name}
            maxLength={20}
            aria-label="新模板名字"
            placeholder="模板名字"
            onChange={(event) => { setName(event.target.value); }}
          />
          <Input
            value={desc}
            maxLength={60}
            aria-label="新模板副标题"
            placeholder="副标题（可留空）"
            onChange={(event) => { setDesc(event.target.value); }}
          />
        </div>
      </Modal>
    </>
  );
}
